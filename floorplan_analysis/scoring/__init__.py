"""Spec sections 3 and 4: derived fields in, scores out. No model, no image.

  - `signals.py` — one function per row of the spec's tables. Each returns a
    signed delta *and* whether it resolved, because "we checked and it was
    unremarkable" has to be distinguishable from "we could not check".
  - `categories.py` — the coverage gate, then base 65 plus the deltas. Under
    60% of a category's signals resolved, the category scores `null` with a
    reason rather than a number built out of absent evidence.
  - `overall.py` — the unweighted mean of the categories that scored.
  - `household.py` — the same five categories re-weighted against a household,
    plus the sub-scores that only exist when the household asked for them.

Nothing here reads geometry: no coordinates, no room shapes, no wall positions,
only types, areas, the adjacency graph and window counts. That is what lets a
survey with no drawing behind it be scored by exactly this code.
"""
