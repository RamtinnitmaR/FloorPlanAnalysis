"""`fpa survey serve`: the plan and its questions on one page, for a phone.

Server-rendered HTML, no build step and no npm. The state is the draft on disk
and nothing else, so every route is a pure function of it — nothing to expire,
nothing lost on a restart, and a half-answered question survives a reload.

  - `app.py` — the routes. Answers, corrections, the report, the PNG.
  - `context.py` — a page as a pure function of a draft: the `canvas.html`
    context, and one submitted form to the dict `Group.apply` wants. No
    framework, so a host that is not FastAPI can serve the same pages.
  - `canvas.py` — the layout as clickable SVG: every room an `<a>`, the browser
    doing the Persian bidi, the selection a CSS class.
  - `store.py` — drafts on disk under an unguessable id.
  - `templates/` — Jinja, Persian, RTL. Every URL is written against `base`,
    which is where the current draft lives, so the pages mount anywhere. The
    project's only JavaScript lives in `canvas.html`: about a hundred and fifty
    inline lines for dragging, an enhancement that every correction also has a
    form behind.

Only `app.py` needs the `web` extra (`pip install -e ".[web]"`); this package's
`__init__` imports nothing, so `context.py`, `canvas.py` and the templates are
reachable without it. Nothing else in the project imports this package, so
surveying, checking and scoring work without it either.
"""
