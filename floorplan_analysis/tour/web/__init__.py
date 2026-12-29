"""`fpa tour serve`: the viewer a buyer opens and the page an agent works in.

  - `app.py` — the routes: public pages under `/v/`, editing under `/e/`, and a
    small JSON API for the application that owns the listings.
  - `static/` — the viewer and the editor, plain JavaScript and CSS.
  - `templates/` — the agent's pages, on the survey's own `base.html`.

Only `app.py` needs the `web` extra. The viewer page itself comes out of
`tour/view.py`, which needs nothing.
"""
