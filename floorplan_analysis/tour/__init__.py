"""The virtual tour: 360° photographs of a home, joined up the way it is.

A buyer opens a link, stands in the reception, drags to look around, and taps
the doorway to walk into the hall. The floor plan in the corner shows where they
are standing and which way they are facing.

What this package adds over a folder of panoramas is that the joining-up is not
done by hand. The survey already knows which rooms connect and through what, and
`survey/layout.py` already puts each doorway somewhere. So a photograph needs
two facts — which room it was taken in, and which way it faces — and every
"go to the next room" arrow in it follows from the plan.

  - `model.py` — the tour. The whole state, one JSON document.
  - `plan.py` — a survey draft to the snapshot of the plan a tour keeps.
  - `geometry.py` — bearings, alignment, and the arrows. Pure functions.
  - `images.py` — one upload to a clean full-sphere JPEG at several sizes.
  - `checklist.py` — what is missing, stated as what the buyer will notice.
  - `store.py` — tours on disk; the public id cannot be turned into the secret one.
  - `view.py` — what the viewer is sent, and the single-file export.
  - `web/` — the routes, the viewer and the editor.

The dependency runs one way: this imports the survey, and nothing in the survey
or the scoring imports this. A tour cannot change a score.
"""
