"""The canvas: the plan and its questions on one page.

The linear wizard asked a fixed sequence and the visitor answered it in order.
This inverts that — the map is the interface, and tapping a room asks that
room's outstanding questions. Which questions those are, and what an answer
does, comes from `survey/questions.py`, the same module the terminal wizard
reads, so the two cannot grow apart.

Every route is stateless. The state of a survey is its draft on disk; a page is
a pure function of that draft plus which room is selected. There is no session
to expire and nothing to lose when the server restarts.
"""

from __future__ import annotations

import io
import json
import os
from pathlib import Path

from fastapi import FastAPI, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates

from ... import fa
from .. import checklist as checklist_mod
from .. import layout as layout_mod
from .. import questions as questions_mod
from ..model import LayoutHint, LayoutSwap, SurveyDraft
from ..score import score as score_draft
from .context import canvas_context, values_from_form
from .store import DraftStore

TEMPLATES = Path(__file__).parent / "templates"


def create_app(
    root: Path | str = ".fpa-surveys", tours: Path | str | None = None
) -> FastAPI:
    """The canvas. Given somewhere to keep `tours`, it also makes those."""
    app = FastAPI(title="برداشت پلان", docs_url=None, redoc_url=None)
    templates = Jinja2Templates(directory=str(TEMPLATES))
    # Templates hand this counts and bounds as well as strings; `to_fa_digits`
    # is a string function and stays one, so the coercion lives here.
    templates.env.filters["fa"] = lambda value: fa.to_fa_digits(str(value))
    store = DraftStore(Path(root))
    tour_store = None
    if tours is not None:
        # Imported here because this is the only line in the survey that knows
        # tours exist. The dependency otherwise runs the other way.
        from ...tour.store import TourStore
        from ...tour.web.app import create_router

        tour_store = TourStore(tours)
        app.include_router(create_router(
            tour_store, store,
            token=os.environ.get("FPA_TOUR_TOKEN") or None,
            public_url=os.environ.get("FPA_TOUR_URL") or None,
        ))

    def page(request: Request, name: str, **context) -> HTMLResponse:
        return templates.TemplateResponse(
            request=request, name=name, context={"fa": fa, **context}
        )

    def canvas_page(request: Request, draft_id: str, draft: SurveyDraft, room: str | None):
        context, changed = canvas_context(draft, room, base=f"/p/{draft_id}")
        if changed:
            store.save(draft_id, draft)
        return page(request, "canvas.html", **context)

    # --- entry points --------------------------------------------------------

    @app.get("/", response_class=HTMLResponse)
    def home(request: Request):
        return page(request, "home.html")

    @app.post("/start")
    def start(resume: str = Form(default="")):
        draft = None
        if resume.strip():
            try:
                draft = SurveyDraft.model_validate(json.loads(resume))
            except Exception:  # noqa: BLE001 - a bad paste is a user error
                return RedirectResponse("/?bad=1", status_code=303)
        return RedirectResponse(f"/p/{store.create(draft)}", status_code=303)

    # --- the canvas ----------------------------------------------------------

    @app.get("/p/{draft_id}", response_class=HTMLResponse)
    def plan_page(request: Request, draft_id: str, room: str | None = None):
        draft = store.load(draft_id)
        if draft is None:
            return RedirectResponse("/", status_code=303)
        return canvas_page(request, draft_id, draft, room)

    @app.post("/p/{draft_id}/answer")
    async def answer(request: Request, draft_id: str):
        """Apply one question group to one space, then come back to the map."""
        draft = store.load(draft_id)
        if draft is None:
            return RedirectResponse("/", status_code=303)

        form = await request.form()
        group_id = form.get("group")
        room = form.get("room") or None

        questions_mod.settle(draft)
        pool = (
            questions_mod.plan_level(draft)
            # Offered again once answered, so an outline or a door swing can be
            # corrected; `plan_level` stops listing the shape after the first time.
            + [questions_mod.SHAPE]
            + (questions_mod.outstanding(draft, room) if room else [])
            + (questions_mod.answered(draft, room) if room else [])
            + (questions_mod.door_groups(draft, room) if room else [])
        )
        group = next((g for g in pool if g.id == group_id), None)
        if group is not None:
            group.apply(draft, room, values_from_form(group, form))
            store.save(draft_id, draft)

        suffix = f"?room={room}" if room else ""
        return RedirectResponse(f"/p/{draft_id}{suffix}", status_code=303)

    @app.post("/p/{draft_id}/add")
    async def add(request: Request, draft_id: str):
        """A new room, joined to whichever one the visitor came from."""
        draft = store.load(draft_id)
        if draft is None:
            return RedirectResponse("/", status_code=303)

        form = await request.form()
        space_type = form.get("space_type")
        if not space_type:
            return RedirectResponse(f"/p/{draft_id}", status_code=303)

        from_id = form.get("from_id") or None
        space = questions_mod.add_space(
            draft, space_type,
            from_id=from_id,
            opening=form.get("opening") or None,
            label=(form.get("label") or "").strip() or None,
        )
        # The first room recorded is where the front door lands, which four
        # scoring signals key off — so it is set here rather than asked later.
        if not draft.entries:
            from ..model import SurveyEntry

            draft.entries.append(SurveyEntry(space_id=space.id, role="front"))
        store.save(draft_id, draft)
        return RedirectResponse(f"/p/{draft_id}?room={space.id}", status_code=303)

    @app.post("/p/{draft_id}/pin")
    def pin(draft_id: str, space_id: str = Form(...), wall: str = Form(...)):
        draft = store.load(draft_id)
        if draft is None:
            return RedirectResponse("/", status_code=303)
        draft.layout_hints = [h for h in draft.layout_hints if h.space_id != space_id]
        if wall in {"north", "south", "east", "west"}:
            draft.layout_hints.append(LayoutHint(space_id=space_id, wall=wall))
        # The remembered order is about to be wrong: a pin deliberately moves
        # rooms, so holding the old arrangement would fight the correction.
        draft.layout_order = []
        store.save(draft_id, draft)
        return RedirectResponse(f"/p/{draft_id}?room={space_id}", status_code=303)

    @app.post("/p/{draft_id}/swap")
    def swap(draft_id: str, a: str = Form(...), b: str = Form(...)):
        """Two rooms dragged onto each other."""
        draft = store.load(draft_id)
        if draft is None:
            return RedirectResponse("/", status_code=303)
        if a != b and draft.by_id(a) and draft.by_id(b):
            draft.layout_swaps.append(LayoutSwap(a=a, b=b))
        store.save(draft_id, draft)
        return RedirectResponse(f"/p/{draft_id}?room={a}", status_code=303)

    @app.post("/p/{draft_id}/nudge")
    def nudge(
        draft_id: str,
        cut: str = Form(...),
        fraction: float = Form(...),
        room: str = Form(default=""),
    ):
        """One wall dragged. `cut` names a node of the dissection's tree."""
        draft = store.load(draft_id)
        if draft is None:
            return RedirectResponse("/", status_code=303)
        # The order has to be pinned before the edit means anything: a cut path
        # only identifies a wall within one particular arrangement.
        plan = layout_mod.build(draft)
        if plan.order and not draft.layout_order:
            draft.layout_order = plan.order
        if any(handle.path == cut for handle in plan.handles):
            draft.layout_cuts[cut] = float(fraction)
            # Recording an edit freezes the search, and a frozen solve is not
            # bit-for-bit the one that drew the handle: it takes the remembered
            # order without the perturbation that may have won. Measured across
            # sixty notched plans the tree came out the same every time, but
            # "it has not happened yet" is not the same as "it cannot", and an
            # edit that names no wall would pin the arrangement in exchange for
            # moving nothing. Cheap to check, because the second solve is the
            # frozen one and returns immediately.
            if not any(h.path == cut for h in layout_mod.build(draft).handles):
                del draft.layout_cuts[cut]
        store.save(draft_id, draft)
        suffix = f"?room={room}" if room else ""
        return RedirectResponse(f"/p/{draft_id}{suffix}", status_code=303)

    @app.post("/p/{draft_id}/outline")
    def outline(
        draft_id: str,
        index: int = Form(...),
        position: str = Form(...),
        kind: str = Form(default="corner"),
    ):
        """A corner or an outer wall of the building, dragged.

        The first such drag turns the shape from a description into a
        specification: until now the solver was free to choose the proportions
        of a bitten corner, and from here the visitor has said what they are.
        """
        draft = store.load(draft_id)
        if draft is None:
            return RedirectResponse("/", status_code=303)

        plan = layout_mod.build(draft)
        points = draft.layout_outline or plan.normalized_outline()
        numbers = [float(value) for value in position.split(",")]
        if kind == "wall":
            moved = layout_mod.move_wall(points, index, numbers[0])
        else:
            moved = layout_mod.move_corner(points, index, numbers[0], numbers[1])

        # None means the drag folded the building in on itself. Refusing it
        # leaves the plan exactly as it was, which is the only honest outcome:
        # there is no nearest valid shape that is still what they asked for.
        if moved is not None:
            draft.layout_outline = moved
            if plan.order and not draft.layout_order:
                draft.layout_order = plan.order
        store.save(draft_id, draft)
        return RedirectResponse(f"/p/{draft_id}", status_code=303)

    @app.post("/p/{draft_id}/turn")
    def turn(draft_id: str, space_id: str = Form(...), room: str = Form(default="")):
        """Turn a room a quarter turn, by turning the cut that shaped it.

        Not the room on its own — that is not a thing a dissection can do. A
        room's rectangle is a leaf whose proportions come from the chain of cuts
        above it, so turning one alone would overlap its neighbour or leave a
        hole. Flipping the cut turns the room *and the one beside it*, exactly,
        and that is what the button says.
        """
        draft = store.load(draft_id)
        if draft is None:
            return RedirectResponse("/", status_code=303)

        plan = layout_mod.build(draft)
        path = plan.cut_of(space_id)
        if path is not None:
            was = next((h for h in plan.handles if h.path == path), None)
            if was is not None:
                draft.layout_axes[path] = "h" if was.vertical else "v"
                if plan.order and not draft.layout_order:
                    draft.layout_order = plan.order
        store.save(draft_id, draft)
        suffix = f"?room={room or space_id}"
        return RedirectResponse(f"/p/{draft_id}{suffix}", status_code=303)

    @app.post("/p/{draft_id}/reset-layout")
    def reset_layout(draft_id: str):
        """Give the drawing back to the solver.

        Manual edits freeze the arrangement, so there has to be a way out that
        is not "start the survey again".
        """
        draft = store.load(draft_id)
        if draft is None:
            return RedirectResponse("/", status_code=303)
        draft.layout_cuts = {}
        draft.layout_swaps = []
        draft.layout_axes = {}
        draft.layout_outline = []
        draft.layout_hints = []
        draft.layout_order = []
        store.save(draft_id, draft)
        return RedirectResponse(f"/p/{draft_id}", status_code=303)

    # --- results -------------------------------------------------------------

    @app.get("/p/{draft_id}/report", response_class=HTMLResponse)
    def report_page(request: Request, draft_id: str):
        draft = store.load(draft_id)
        if draft is None:
            return RedirectResponse("/", status_code=303)
        return page(
            request, "report.html",
            base=f"/p/{draft_id}", draft=draft,
            report=score_draft(draft),
            gaps=checklist_mod.check(draft),
            can_tour=tour_store is not None and bool(draft.spaces),
        )

    @app.post("/p/{draft_id}/tour")
    def tour(draft_id: str):
        """The tour of this property: the one it has, or a new one."""
        draft = store.load(draft_id)
        if draft is None or tour_store is None or not draft.spaces:
            return RedirectResponse(f"/p/{draft_id}" if draft else "/", status_code=303)

        from ...tour.plan import snapshot

        found = next((t for t in tour_store.all() if t.draft_id == draft_id), None)
        if found is None:
            found = tour_store.create(draft_id=draft_id, plan=snapshot(draft))
        return RedirectResponse(f"/e/{found.edit_id}", status_code=303)

    @app.get("/p/{draft_id}/plan.png")
    def plan_png(draft_id: str):
        draft = store.load(draft_id)
        if draft is None or not draft.spaces:
            return Response(status_code=404)

        from .. import text as text_mod

        if (problem := text_mod.requirements_error()) is not None:
            # The canvas and the score never needed the PNG, so a missing
            # optional dependency degrades this one route and nothing else.
            return Response(
                problem, media_type="text/plain; charset=utf-8", status_code=503
            )

        from .. import render as render_mod

        buffer = io.BytesIO()
        render_mod.render(draft, layout_mod.build(draft)).save(buffer, format="PNG")
        return Response(buffer.getvalue(), media_type="image/png")

    @app.get("/p/{draft_id}/draft.json")
    def draft_json(draft_id: str):
        draft = store.load(draft_id)
        if draft is None:
            return Response(status_code=404)
        return Response(
            json.dumps(draft.model_dump(), ensure_ascii=False, indent=2),
            media_type="application/json; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{draft_id}.json"'},
        )

    return app
