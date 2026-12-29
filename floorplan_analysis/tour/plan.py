"""A survey draft to the plan a tour keeps.

The doors come from `layout.realized` and the windows from
`canvas.window_segments` — the same two sources the drawing is made from. An arrow pointing at a door that the plan
beside it draws somewhere else would be worse than no arrow.
"""

from __future__ import annotations

from collections import Counter

from .. import fa
from ..survey import layout as layout_mod
from ..survey.layout import Layout
from ..survey.model import SurveyDraft, SurveySpace
from ..survey.web import canvas
from .model import PlanDoor, PlanRoom, PlanWindow, TourPlan


def _names(draft: SurveyDraft) -> dict[str, str]:
    base = {s.id: fa.space_name(s.label, s.type) for s in draft.spaces}
    repeated = {name for name, n in Counter(base.values()).items() if n > 1}
    seen: Counter[str] = Counter()
    out: dict[str, str] = {}
    for space in draft.spaces:
        name = base[space.id]
        if name not in repeated:
            out[space.id] = name
        elif space.is_master:
            out[space.id] = f"{name} اصلی"
        else:
            seen[name] += 1
            out[space.id] = f"{name} {fa.num(seen[name])}"
    return out


def _area(space: SurveySpace) -> float | None:
    if not space.has_size:
        return None
    return round(space.area_sqm or space.width_m * space.length_m, 1)


def snapshot(draft: SurveyDraft, layout: Layout | None = None) -> TourPlan | None:
    """The plan for a tour, or None when the survey has no rooms yet."""
    layout = layout or layout_mod.build(draft)
    if not layout.rooms:
        return None

    names = _names(draft)
    rooms = []
    for space in draft.spaces:
        rect = layout.rooms.get(space.id)
        if rect is None:
            continue
        rooms.append(
            PlanRoom(
                id=space.id, name=names[space.id], type=space.type,
                area_sqm=_area(space),
                x0=rect.x0, y0=rect.y0, x1=rect.x1, y1=rect.y1,
            )
        )

    doors = []
    for adjacency in layout.realized:
        x, y = adjacency.segment.midpoint
        doors.append(PlanDoor(a=adjacency.a, b=adjacency.b, kind=adjacency.kind, x=x, y=y))

    windows = [
        PlanWindow(room=space_id, wall=wall, x=seg.midpoint[0], y=seg.midpoint[1])
        for space_id, wall, seg in canvas.window_segments(draft, layout)
    ]
    return TourPlan(
        rooms=rooms, doors=doors, windows=windows,
        north_known=draft.north_known,
        svg=canvas.svg(draft, layout, editable=False),
    )
