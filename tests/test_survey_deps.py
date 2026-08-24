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

# Everything the canvas needs to draw a page and apply an answer.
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


def test_scoring_a_draft_still_costs_the_extraction_stack() -> None:
    """The counter-example, recorded rather than fixed.

    `survey/score.py` imports `ExtractionClient` at module scope for a type it
    only uses when asked for a narrative, so scoring — which needs no model
    call at all — drags in the whole extraction stack anyway. A host that wants
    the report page pays for it today. Making the import lazy would move
    `score` into the set above; until then this test says which side it is on,
    so the day it moves is a deliberate one.
    """
    assert _imports(("floorplan_analysis.survey.score",)) & {"google", "httpx"}
