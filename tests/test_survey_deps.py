"""What the survey path is allowed to import.

The canvas is server-rendered HTML over a draft: no image, no model call, no
credentials. That is a claim about dependencies, not just about behaviour, and
it is what lets a host embed the canvas without taking on the extraction stack —
`google-genai`, `httpx` and Pillow are megabytes of wheel that page never
touches.

Nothing enforces it but this file. A stray module-level `from ..extract import
...` inside `survey/` would keep every test passing and silently double the
install, which is exactly the kind of regression that only shows up as a build
that got slower for no reason anyone can name.

Run in a subprocess because `sys.modules` is global: by the time pytest reaches
this file, another test has already imported half the project.
"""

from __future__ import annotations

import subprocess
import sys

# Everything the canvas needs to draw a page, apply an answer, and score.
SURVEY_PATH = (
    "floorplan_analysis.fa",
    "floorplan_analysis.survey.model",
    "floorplan_analysis.survey.questions",
    "floorplan_analysis.survey.layout",
    "floorplan_analysis.survey.checklist",
    "floorplan_analysis.survey.compile",
    "floorplan_analysis.survey.script",
    "floorplan_analysis.survey.web.canvas",
    "floorplan_analysis.survey.web.context",
    # Scoring belongs here as of the lazy-import change: a draft goes through
    # `pipeline.score_passes` without a client, and every provider- and
    # image-touching import along that chain is now deferred to the call that
    # actually needs one.
    "floorplan_analysis.survey.score",
)

# Pillow is deliberately in here: `survey/render.py` needs it, but the canvas
# does not, and the difference is the whole point of the `render` extra.
FORBIDDEN = ("google", "httpx", "fastapi", "starlette", "jinja2", "PIL")


def _imports(modules: tuple[str, ...]) -> set[str]:
    """Top-level third-party modules left in `sys.modules` after importing these."""
    program = (
        "import sys\n"
        + "".join(f"import {name}\n" for name in modules)
        + "print(' '.join(sorted({m.split('.')[0] for m in sys.modules})))"
    )
    done = subprocess.run(
        [sys.executable, "-c", program], capture_output=True, text=True, check=True
    )
    return set(done.stdout.split())


def test_the_canvas_needs_nothing_but_pydantic() -> None:
    loaded = _imports(SURVEY_PATH)
    assert not loaded & set(FORBIDDEN), (
        "the survey canvas pulled in " + ", ".join(sorted(loaded & set(FORBIDDEN)))
    )
    # The positive half: if this ever fails, pydantic was dropped and the
    # assertion above became vacuous.
    assert "pydantic" in loaded


def test_showing_a_tour_needs_nothing_but_pydantic() -> None:
    """A host serves a finished tour the same way it serves the canvas.

    Only accepting photographs needs Pillow, and only `tour/web` needs FastAPI.
    """
    loaded = _imports((
        "floorplan_analysis.tour.view",
        "floorplan_analysis.tour.plan",
        "floorplan_analysis.tour.store",
        "floorplan_analysis.tour.geometry",
        "floorplan_analysis.tour.checklist",
    ))
    assert not loaded & set(FORBIDDEN), (
        "a tour page pulled in " + ", ".join(sorted(loaded & set(FORBIDDEN)))
    )


def test_analysing_an_image_still_pays_for_what_it_uses() -> None:
    """The other side of the line, so the deferral above cannot go too far.

    `analyze()` genuinely needs the provider stack and Pillow, and the lazy
    imports are an optimisation for callers that never reach it — not a claim
    that the extraction path is free. If this ever fails, an import was deferred
    past the point where it is actually used and the failure will surface as an
    ImportError inside a vision pass rather than at startup.
    """
    loaded = _imports(("floorplan_analysis.pipeline",))
    assert not loaded & {"google", "httpx", "PIL"}, (
        "importing the pipeline should stay cheap; it pulled in "
        + ", ".join(sorted(loaded & {"google", "httpx", "PIL"}))
    )

    program = (
        "import floorplan_analysis.pipeline as p, inspect, sys\n"
        # Reaching into the function bodies is the only way to check a deferred
        # import without paying for it: calling analyze() would need a key.
        "src = inspect.getsource(p)\n"
        "assert 'from .extract.client import ExtractionClient' in src\n"
        "assert 'from .extract.passes import run_all' in src\n"
        "assert 'from .ingest import ingest' in src\n"
        "print('ok')"
    )
    done = subprocess.run(
        [sys.executable, "-c", program], capture_output=True, text=True
    )
    assert done.returncode == 0, done.stderr
    assert done.stdout.strip() == "ok"
