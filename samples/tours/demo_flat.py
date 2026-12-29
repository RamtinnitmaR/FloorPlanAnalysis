"""The flat in the sample tour: a hand-drawn plan of a home that does not exist.

Two bedrooms, about 113 m², facing south. Written as an ordinary survey draft
plus the rectangles, because the solver's own arrangement of a flat is a
schematic, and this one has to match a building you can stand in.

    python samples/tours/demo_flat.py      # rebuild samples/tours from the renders

`render_demo.py` next door is what made the photographs.
"""

from __future__ import annotations

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent.parent))

from floorplan_analysis.survey import layout as layout_mod  # noqa: E402
from floorplan_analysis.survey.layout import Layout, Rect  # noqa: E402
from floorplan_analysis.survey.model import (  # noqa: E402
    SurveyConnection,
    SurveyDraft,
    SurveyEntry,
    SurveySpace,
    WindowGroup,
)

# id: (type, label, rectangle in metres with y running south, {wall: windows})
ROOMS = {
    "s01": ("foyer", "ورودی", (3.8, 0.0, 6.0, 3.8), {}),
    "s02": ("reception", "پذیرایی", (0.0, 3.8, 8.2, 8.4), {"west": 1, "south": 1}),
    "s03": ("kitchen", "آشپزخانه", (0.0, 0.0, 3.8, 3.8), {"north": 1}),
    "s04": ("toilet", "سرویس بهداشتی", (6.0, 0.0, 7.6, 1.9), {}),
    "s05": ("hall", "راهرو", (6.0, 1.9, 9.4, 3.8), {}),
    "s06": ("bathroom", "حمام", (7.6, 0.0, 9.4, 1.9), {}),
    "s07": ("bedroom", "اتاق خواب", (8.2, 3.8, 12.6, 8.4), {"south": 1, "east": 1}),
    "s08": ("bedroom", "اتاق کودک", (9.4, 0.0, 12.6, 3.8), {"north": 1}),
    "s09": ("balcony", "بالکن", (2.0, 8.4, 6.4, 9.9), {}),
}
DOORS = [
    ("s01", "s02", "cased_opening"),
    ("s02", "s03", "open_boundary"),
    ("s01", "s04", "swing_door"),
    ("s01", "s05", "cased_opening"),
    ("s05", "s06", "pocket_door"),
    ("s05", "s07", "swing_door"),
    ("s05", "s08", "swing_door"),
    ("s02", "s09", "sliding_door"),
]

# photograph: (room, x, y, bearing its middle faces)
CAMERAS = {
    "foyer": ("s01", 4.9, 2.2, 180.0),
    "living": ("s02", 3.9, 5.7, 250.0),
    "dining": ("s02", 5.5, 7.3, 55.0),
    "kitchen": ("s03", 2.0, 1.6, 200.0),
    "hall": ("s05", 7.5, 2.85, 90.0),
    "master": ("s07", 11.0, 5.6, 235.0),
    "child": ("s08", 10.8, 2.3, 30.0),
    "bath": ("s06", 8.6, 1.02, 75.0),
    "balcony": ("s09", 4.6, 9.1, 180.0),
}

# Where each photograph opens: the room's good side, with a way on in view.
OPENS_ON = {
    "foyer": -30.0, "living": 40.0, "dining": -55.0, "kitchen": -2.0,
    "master": 25.0, "child": 38.0, "bath": 72.0, "balcony": 62.0,
}


def draft() -> SurveyDraft:
    out = SurveyDraft(
        north_known=True, listing_area_sqm=113.0, layout_shape_asked=True,
        entries=[SurveyEntry(space_id="s01", role="front")],
    )
    for space_id, (type_, label, (x0, y0, x1, y1), windows) in ROOMS.items():
        out.spaces.append(SurveySpace(
            id=space_id, type=type_, label=label,
            width_m=round(x1 - x0, 2), length_m=round(y1 - y0, 2),
            provenance="measured", is_master=space_id == "s07", envelope_checked=True,
            windows=[WindowGroup(wall=w, count=n) for w, n in windows.items()],
        ))
    for a, b, kind in DOORS:
        out.connections.append(SurveyConnection(from_id=a, to_id=b, kind=kind, swing_into=b))
    return out


def layout() -> Layout:
    rects = {space_id: Rect(*room[2]) for space_id, room in ROOMS.items()}
    realized, unrealized = layout_mod._resolve(draft(), rects)
    assert not unrealized, unrealized
    return Layout(envelope=Rect(0.0, 0.0, 12.6, 9.9), rooms=rects, realized=realized)


def build(renders: Path) -> None:
    from floorplan_analysis.tour import images, plan
    from floorplan_analysis.tour.model import InfoPoint, Scene, Tour
    from floorplan_analysis.tour.store import TourStore

    store = TourStore(HERE)
    tour = Tour(
        # Fixed, so the address of the sample never changes. Not a secret.
        edit_id="nemoone-tour-edit", title="آپارتمان نمونه، ۱۱۳ متر، دو خوابه",
        plan=plan.snapshot(draft(), layout()), published=True, start="p1",
    )
    for index, (name, (room, x, y, heading)) in enumerate(CAMERAS.items(), start=1):
        shot = images.ingest(
            (renders / f"{name}.jpg").read_bytes(), store.images(tour)
        )
        start = OPENS_ON.get(name, 0.0)
        images.rethumb(store.images(tour), shot.key, start)
        tour.scenes.append(Scene(
            id=f"p{index}", room_id=room, image=shot.key, sizes=shot.sizes,
            heading=heading, x=x, y=y, start_yaw=start,
        ))
    tour.scenes[3].info.append(InfoPoint(
        id="i1", yaw=67.0, pitch=6.0, title="اجاق و هود توکار",
        text="نمونه‌ی یک نکته. مشاور می‌تواند روی هر چیزی در عکس چنین توضیحی بگذارد.",
    ))
    store.save(tour)


if __name__ == "__main__":
    build(Path(sys.argv[1]) if len(sys.argv) > 1 else HERE / "renders")
