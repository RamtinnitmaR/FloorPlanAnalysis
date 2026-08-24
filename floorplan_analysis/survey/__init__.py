"""Surveying a home that has no plan: answers in, the same three passes out.

Most flats a buyer walks into have no drawing, or one nobody will hand over.
This package is the other way in — a guided walk-through a person with no
architectural training can complete while standing in the property, which
compiles to the same `PassA`/`PassB`/`PassC` an image would have produced. So
scoring, findings and the report are the *same code*, with no model call and no
credentials anywhere in the path.

The user never draws. They answer; the tool draws.

  - `model.py` — the draft. It is the whole state: every question and every
    page is a function of it, which is why the web layer needs no session.
  - `questions.py` — what a space still owes and what an answer does to the
    draft. Read by both frontends, so they cannot grow apart.
  - `session.py` + `cliui.py` — the terminal walk, a fixed route; the flow is
    written against a `Frontend` protocol, and the terminal is one of two
    implementations of it.
  - `web/` — the canvas: the map is the interface, in whatever order the
    visitor moves.
  - `measure.py` — the four ways to measure a room, and the rule that a
    derived number is offered rather than recorded.
  - `checklist.py` — the gaps, stated as consequences rather than empty fields.
  - `compile.py` — draft to passes. It sees no geometry at all.
  - `score.py` — the report, offline.
  - `layout.py` + `render_spec.py` + `render.py` + `text.py` — the drawing: a
    dissection into rectangles, sheet geometry, the PNG, and the Persian
    shaping the PNG needs and the browser does for free.

The drawing is downstream of everything. Nothing in compilation or scoring can
see a coordinate, so a correction to the plan cannot move a score — there is a
test that asserts exactly that.
"""
