"""The flat in the sample tour: a hand-drawn plan of a home that does not exist.

Two bedrooms, about 113 m², facing south. Written as an ordinary survey draft
plus the rectangles, because the solver's own arrangement of a flat is a
schematic, and this one has to match a building you can stand in.

    python samples/tours/demo_flat.py      # rebuild samples/tours from the renders

`render_demo.py` next door is what made the photographs.
"""

from __future__ import annotations

import io
import math
import sys
from pathlib import Path

from PIL import Image, ImageChops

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


# --- what an agent would mark in the photographs -------------------------------

LENS_M = 1.5
HALF_WALL_M = 0.05
# Doors an agent marks in the second photograph of the living room, because it
# was taken beside them.
FROM_DINING = {"balcony"}


def outline(name: str) -> list[tuple[float, float]]:
    """The room's floor around the lens, as the photograph shows it."""
    from floorplan_analysis.tour import shape

    room, x, y, heading = CAMERAS[name]
    x0, y0, x1, y1 = ROOMS[room][2]
    x0, y0, x1, y1 = x0 + HALF_WALL_M, y0 + HALF_WALL_M, x1 - HALF_WALL_M, y1 - HALF_WALL_M
    return [
        shape.turn(((a - x) / LENS_M, (b - y) / LENS_M), -heading)
        for a, b in ((x1, y0), (x1, y1), (x0, y1), (x0, y0))
    ]


def yaw_to(name: str, x: float, y: float) -> float:
    """Where in the photograph a spot in the flat is."""
    _, cx, cy, heading = CAMERAS[name]
    return math.degrees(math.atan2(x - cx, -(y - cy))) - heading


def doors() -> list[tuple[str, str, float, str]]:
    """(photograph, the photograph beyond, yaw of the door, its kind), both ways."""
    taken: dict[str, list[str]] = {}
    for name, (room, *_) in CAMERAS.items():
        taken.setdefault(room, []).append(name)
    out = []
    for adjacency in layout().realized:
        if adjacency.a not in taken or adjacency.b not in taken:
            continue
        ends = {adjacency.a: taken[adjacency.a][0], adjacency.b: taken[adjacency.b][0]}
        for name in ends.values():
            if name in FROM_DINING and "s02" in ends:
                ends["s02"] = "dining"
        first, second = ends.values()
        x, y = adjacency.segment.midpoint
        out.append((first, second, yaw_to(first, x, y), adjacency.kind))
        out.append((second, first, yaw_to(second, x, y), adjacency.kind))
    # One more in the second photograph of the living room, already marked in the
    # first. It is what says which way round that photograph is.
    x, y = next(a.segment.midpoint for a in layout().realized if {a.a, a.b} == {"s02", "s03"})
    out.append(("dining", "kitchen", yaw_to("dining", x, y), "open_boundary"))
    return out


def windows() -> list[tuple[str, float]]:
    from floorplan_analysis.survey.web import canvas

    seen = {room: name for name, (room, *_) in reversed(CAMERAS.items())}
    return [
        (seen[room], yaw_to(seen[room], *segment.midpoint))
        for room, _, segment in canvas.window_segments(draft(), layout()) if room in seen
    ]


# Ordinary photographs, cut out of the panoramas: (photograph, yaw, pitch, how
# much of the view across).
PICTURES = [
    ("living", 18.0, -8.0, 84.0), ("living", -86.0, -6.0, 78.0), ("dining", -4.0, -10.0, 80.0),
    ("kitchen", 72.0, -8.0, 84.0), ("kitchen", -18.0, -12.0, 78.0), ("master", 8.0, -10.0, 84.0),
    ("child", 40.0, -14.0, 84.0), ("bath", 62.0, -14.0, 80.0), ("balcony", 40.0, -8.0, 84.0),
]


def cut(panorama: Image.Image, yaw: float, pitch: float, across: float) -> Image.Image:
    """What an ordinary camera would have taken from the same spot."""
    width, height, cell = 1500, 1000, 20
    tan = math.tan(math.radians(across / 2))
    cp, sp = math.cos(math.radians(pitch)), math.sin(math.radians(pitch))

    def source(px: int, py: int) -> tuple[float, float]:
        x = (2 * px / width - 1) * tan
        y = (1 - 2 * py / height) * tan * height / width
        up, ahead = y * cp + sp, cp - y * sp
        turn = math.degrees(math.atan2(x, ahead)) + yaw
        tilt = math.degrees(math.atan2(up, math.hypot(x, ahead)))
        # From the middle of an image rolled to face `yaw`, so no seam is crossed.
        return ((turn - yaw) / 360 + 0.5) * panorama.width, (0.5 - tilt / 180) * panorama.height

    shift = round(yaw / 360 * panorama.width)
    rolled = ImageChops.offset(panorama, -shift, 0)
    mesh = []
    for left in range(0, width, cell):
        for top in range(0, height, cell):
            corners = [(left, top), (left, top + cell), (left + cell, top + cell), (left + cell, top)]
            mesh.append((
                (left, top, left + cell, top + cell),
                tuple(v for corner in corners for v in source(*corner)),
            ))
    return rolled.transform((width, height), Image.Transform.MESH, mesh, Image.Resampling.BICUBIC)


def build(renders: Path, *, where: Path = HERE, marked: bool = True) -> None:
    """The sample tour: photographs in, and then only what an agent would do.

    `marked=False` stops after the upload, for trying the agent's page by hand.
    """
    from floorplan_analysis.tour import edit, images
    from floorplan_analysis.tour.model import Tour
    from floorplan_analysis.tour.store import TourStore

    store = TourStore(where)
    tour = Tour(
        # Fixed, so the address of the sample never changes. Not a secret.
        edit_id="nemoone-tour-edit", title="آپارتمان نمونه، دو خوابه", published=marked, start="p1",
    )
    scenes = {}
    for name, (room, *_) in CAMERAS.items():
        shot = images.ingest((renders / f"{name}.jpg").read_bytes(), store.images(tour))
        scenes[name] = edit.add_photo(tour, shot, label=ROOMS[room][1] if marked else None)
        if marked:
            edit.set_start_view(scenes[name], store.images(tour), OPENS_ON.get(name, 0.0), -6.0)
    if marked:
        edit.set_same_room(tour, scenes["dining"], scenes["living"].id)
        for name, scene in scenes.items():
            assert edit.set_shape(tour, scene, outline(name), (2.8 - LENS_M) / LENS_M)
        for name, beyond, yaw, kind in doors():
            assert edit.mark_passage(tour, scenes[name], scenes[beyond].id, yaw, kind)
        for name, yaw in windows():
            edit.mark_window(tour, scenes[name], yaw)
        edit.add_info(
            scenes["kitchen"], "اجاق و هود توکار",
            "نمونه‌ی یک نکته. مشاور می‌تواند روی هر چیزی در عکس چنین توضیحی بگذارد.", 67.0, 6.0,
        )
        for name, yaw, pitch, across in PICTURES:
            out = io.BytesIO()
            with Image.open(renders / f"{name}.jpg") as panorama:
                cut(panorama.convert("RGB"), yaw, pitch, across).save(out, "JPEG", quality=92)
            edit.add_picture(
                tour, scenes[name], images.ingest_picture(out.getvalue(), store.images(tour)))
    store.save(tour)


if __name__ == "__main__":
    build(Path(sys.argv[1]) if len(sys.argv) > 1 else HERE / "renders")
