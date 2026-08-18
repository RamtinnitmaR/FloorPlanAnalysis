"""The web frontend: the walk-through, the checklist, the score and the plan.

Server-rendered on purpose. The whole point of this surface is someone standing
in a flat on a phone, and a page of HTML with a form on it loads on a bad
connection in a way a bundle does not. It also means the Persian is rendered by
the browser, which does bidi properly and needs none of the shaping machinery
`survey/text.py` has to do for the PNG.

Every route reads or writes exactly the same `SurveyDraft` the CLI does, in the
same JSON, so a visit started here finishes in `fpa survey score` and the other
way round.
"""

from __future__ import annotations

import io
import json
from pathlib import Path

from fastapi import FastAPI, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates

from ... import fa
from .. import checklist as checklist_mod
from .. import layout as layout_mod
from ..model import LayoutHint, SurveyDraft
from ..score import score as score_draft
from .sessions import VisitStore, parse_answer

TEMPLATES = Path(__file__).parent / "templates"


def create_app(root: Path | str = ".fpa-surveys") -> FastAPI:
    app = FastAPI(title="برداشت پلان", docs_url=None, redoc_url=None)
    templates = Jinja2Templates(directory=str(TEMPLATES))
    # Templates hand this counts and bounds as well as strings; `to_fa_digits`
    # is a string function and stays one, so the coercion lives here.
    templates.env.filters["fa"] = lambda value: fa.to_fa_digits(str(value))
    store = VisitStore(Path(root))

    def page(request: Request, name: str, **context) -> HTMLResponse:
        return templates.TemplateResponse(
            request=request, name=name, context={"fa": fa, **context}
        )

    def load(visit_id: str):
        visit = store.get(visit_id)
        if visit is None:
            return None, RedirectResponse("/", status_code=303)
        return visit, None

    # --- start ---------------------------------------------------------------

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
        visit = store.start(draft)
        return RedirectResponse(f"/v/{visit.id}", status_code=303)

    # --- the walk-through ----------------------------------------------------

    @app.get("/v/{visit_id}", response_class=HTMLResponse)
    def ask(request: Request, visit_id: str):
        visit, redirect = load(visit_id)
        if redirect:
            return redirect

        prompt = visit.current()
        if prompt is None:
            return RedirectResponse(f"/v/{visit_id}/done", status_code=303)
        return page(
            request,
            "ask.html",
            visit=visit,
            prompt=prompt,
            count=len(visit.draft.spaces) if visit.draft else 0,
        )

    @app.post("/v/{visit_id}")
    async def answer(request: Request, visit_id: str):
        visit, redirect = load(visit_id)
        if redirect:
            return redirect

        # Resolved here rather than trusting a prior GET to have cached it. A
        # POST that arrived first would otherwise be dropped without a word,
        # which is the sort of thing that only shows up as a lost answer.
        prompt = visit.current()
        if prompt is None:
            return RedirectResponse(f"/v/{visit_id}/done", status_code=303)

        form = await request.form()
        payload = {"answer": form.get("answer"), "answers": form.getlist("answers")}
        visit.answer(parse_answer(prompt, payload))
        return RedirectResponse(f"/v/{visit_id}", status_code=303)

    # --- results -------------------------------------------------------------

    @app.get("/v/{visit_id}/done", response_class=HTMLResponse)
    def done(request: Request, visit_id: str):
        visit, redirect = load(visit_id)
        if redirect:
            return redirect
        if visit.draft is None:
            return RedirectResponse("/", status_code=303)

        gaps = checklist_mod.check(visit.draft)
        report = score_draft(visit.draft)
        plan = layout_mod.build(visit.draft)
        return page(
            request,
            "done.html",
            visit=visit,
            gaps=gaps,
            report=report,
            plan=plan,
            draft=visit.draft,
        )

    @app.get("/v/{visit_id}/plan.png")
    def plan_png(visit_id: str):
        visit, _ = load(visit_id)
        if visit is None or visit.draft is None:
            return Response(status_code=404)

        from .. import text as text_mod

        if (problem := text_mod.requirements_error()) is not None:
            # The score never needed the drawing, so a missing optional
            # dependency has to degrade this one page rather than the product.
            return Response(problem, media_type="text/plain; charset=utf-8", status_code=503)

        from .. import render as render_mod

        buffer = io.BytesIO()
        render_mod.render(visit.draft, layout_mod.build(visit.draft)).save(
            buffer, format="PNG"
        )
        return Response(buffer.getvalue(), media_type="image/png")

    @app.get("/v/{visit_id}/draft.json")
    def draft_json(visit_id: str):
        visit, _ = load(visit_id)
        if visit is None or visit.draft is None:
            return Response(status_code=404)
        return Response(
            json.dumps(visit.draft.model_dump(), ensure_ascii=False, indent=2),
            media_type="application/json; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{visit_id}.json"'},
        )

    # --- layout correction ---------------------------------------------------

    @app.post("/v/{visit_id}/pin")
    def pin(visit_id: str, space_id: str = Form(...), wall: str = Form(...)):
        visit, redirect = load(visit_id)
        if redirect:
            return redirect
        if visit.draft is None:
            return RedirectResponse("/", status_code=303)

        draft = visit.draft
        draft.layout_hints = [h for h in draft.layout_hints if h.space_id != space_id]
        if wall in {"north", "south", "east", "west"}:
            draft.layout_hints.append(LayoutHint(space_id=space_id, wall=wall))
        visit.save()
        return RedirectResponse(f"/v/{visit_id}/done#plan", status_code=303)

    return app
