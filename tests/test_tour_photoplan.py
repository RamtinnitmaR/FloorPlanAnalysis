"""A floor plan from photographs alone.

The sample flat makes this testable: its photographs were rendered from a plan,
so where every camera stood and which way it faced is known to the millimetre.
The assembler is given only what an agent marks in the pictures, and has to
arrive back at the flat.
"""

from __future__ import annotations

import io
import math
import random
import sys
from pathlib import Path

import pytest
from PIL import Image

from floorplan_analysis.tour import checklist, edit, geometry, images, photoplan, shape, view
from floorplan_analysis.tour.model import Scene, Tour
from floorplan_analysis.tour.plan import snapshot
from floorplan_analysis.tour.store import TourStore

from .test_tour import flat as surveyed_flat
from .test_tour import picture


SAMPLE = Path(__file__).parent.parent / "samples" / "tours"
sys.path.insert(0, str(SAMPLE))
import demo_flat as home  # noqa: E402

RISE = (2.8 - home.LENS_M) / home.LENS_M


def photo(tour: Tour, label: str | None = None, **fields) -> Scene:
    scene = Scene(id=tour.next_scene_id(), label=label, image="0" * 20, sizes=[1024, 4096], **fields)
    tour.scenes.append(scene)
    return scene


def marked_home(shake: float = 0.0) -> tuple[Tour, dict[str, Scene]]:
    """The sample flat as marked by an agent whose hand is `shake` degrees out."""
    hand = random.Random(7)
    tour = Tour(edit_id="secret-edit-id")
    scenes = {n: photo(tour, home.ROOMS[c[0]][1]) for n, c in home.CAMERAS.items()}
    edit.set_same_room(tour, scenes["dining"], scenes["living"].id)
    for name, scene in scenes.items():
        assert edit.set_shape(tour, scene, home.outline(name), RISE)
    for name, beyond, yaw, kind in home.doors():
        edit.mark_passage(tour, scenes[name], scenes[beyond].id, yaw + hand.gauss(0, shake), kind)
    for name, yaw in home.windows():
        edit.mark_window(tour, scenes[name], yaw)
    return tour, scenes


def misplaced(scenes: dict[str, Scene]) -> tuple[float, float]:
    """The worst camera, in metres and degrees, with the first one held still."""
    _, x0, y0, h0 = home.CAMERAS["foyer"]
    first = scenes["foyer"]
    turned = first.heading - h0
    metres = degrees = 0.0
    for name, scene in scenes.items():
        _, x, y, heading = home.CAMERAS[name]
        dx, dy = shape.turn((x - x0, y - y0), turned)
        metres = max(metres, math.hypot(scene.x - first.x - dx, scene.y - first.y - dy))
        degrees = max(degrees, abs(geometry.wrap(scene.heading - heading - turned)))
    return metres, degrees


# --- a room --------------------------------------------------------------------


def test_the_floor_is_as_far_away_as_its_angle_says():
    assert shape.floor_point(0, -45) == pytest.approx((0, -1))
    assert shape.floor_point(90, -45) == pytest.approx((1, 0))
    assert shape.floor_point(0, 5) is None  # the horizon has no floor under it


def test_a_mark_on_a_wall_knows_how_far_the_wall_is():
    box = [(2, -1), (2, 3), (-1, 3), (-1, -1)]
    (x, y), facing, _ = shape.wall_at(box, 0)
    assert (x, y) == pytest.approx((0, -1)) and facing == pytest.approx(0)
    (x, y), facing, _ = shape.wall_at(box, 90)
    assert (x, y) == pytest.approx((2, 0)) and facing == pytest.approx(90)


def test_shaky_corners_come_out_square_and_slanted_walls_stay_slanted():
    hand = random.Random(1)
    room = [(2, -1.5), (2, 2), (-1, 2), (-1, 0.5), (-2.2, 0.5), (-2.2, -1.5)]
    tapped = [shape.turn((x + hand.gauss(0, .05), y + hand.gauss(0, .05)), 33) for x, y in room]
    square = [shape.turn(p, -shape.axis(shape.squared(tapped))) for p in shape.squared(tapped)]
    for (x0, y0), (x1, y1) in shape.edges(square):
        assert min(abs(x1 - x0), abs(y1 - y0)) == pytest.approx(0, abs=1e-6)
    slanted = [(2, -1.5), (2, 2), (-1, 2), (-2, 0), (-2, -1.5)]
    assert shape.squared(slanted)[3] == pytest.approx((-2, 0), abs=.05)
    assert shape.squared(slanted)[2] == pytest.approx((-1, 2), abs=.05)


@pytest.fixture(scope="module")
def guesses():
    """What `guess` makes of the nine rendered rooms, knowing the ceiling."""
    tour = TourStore(SAMPLE).by_edit_id("nemoone-tour-edit")
    folder = TourStore(SAMPLE).images(tour)
    return {
        name: shape.guess_file(folder / f"{scene.image}-1024.jpg", ceiling=RISE)
        for name, scene in zip(home.CAMERAS, tour.scenes)
    }


def test_the_direction_of_the_walls_is_read_off_the_photograph(guesses):
    for name, found in guesses.items():
        off = (shape.axis(found.outline) + home.CAMERAS[name][3] + 45) % 90 - 45
        assert abs(off) < 2, name


def test_the_first_guess_is_worth_correcting_rather_than_redrawing(guesses):
    """Not a claim that it is right. Three walls in four is what makes it quicker
    than starting from nothing, and a change that loses that should be noticed."""
    good = 0
    for name, found in guesses.items():
        room, x, y, heading = home.CAMERAS[name]
        x0, y0, x1, y1 = home.ROOMS[room][2]
        points = [shape.turn(p, heading) for p in found.outline]
        xs = [p[0] * home.LENS_M + x for p in points]
        ys = [p[1] * home.LENS_M + y for p in points]
        good += sum(
            abs(a - b) < 0.3
            for a, b in ((min(xs), x0), (min(ys), y0), (max(xs), x1), (max(ys), y1))
        )
    assert good >= 24, f"{good} of 36 walls"


# --- a flat ---------------------------------------------------------------------


@pytest.mark.parametrize("shake, metres", [(0.0, 0.2), (2.0, 0.35)])
def test_the_flat_puts_itself_together(shake, metres):
    tour, scenes = marked_home(shake)
    assert all(s.x is not None for s in scenes.values())
    out, turned = misplaced(scenes)
    assert out < metres and turned < 0.5
    assert {r.name for r in tour.plan.rooms} == {
        home.ROOMS[c[0]][1] for c in home.CAMERAS.values()
    }
    assert checklist.check(tour) == []


def test_the_measurements_are_the_rooms():
    tour, scenes = marked_home()
    for name in ("living", "kitchen", "bath"):
        x0, y0, x1, y1 = home.ROOMS[home.CAMERAS[name][0]][2]
        room = tour.plan.room(scenes[name].room_id)
        thick = 2 * home.HALF_WALL_M
        assert room.area_sqm == pytest.approx((x1 - x0 - thick) * (y1 - y0 - thick), abs=0.1)


def test_every_arrow_goes_through_the_door_that_was_marked():
    tour, scenes = marked_home()
    for name, beyond, yaw, kind in home.doors():
        if kind == "open_boundary":
            continue  # aimed at the spot, not at the middle of a missing wall
        arrow = next(a for a in geometry.arrows(tour, scenes[name]) if a.to == scenes[beyond].id)
        assert abs(geometry.wrap(arrow.yaw - yaw)) < 6, (name, beyond)


def test_two_photographs_of_one_room_are_one_room():
    tour, scenes = marked_home()
    assert scenes["dining"].room_id == scenes["living"].room_id
    assert tour.names()[scenes["dining"].id] == "پذیرایی (۲)"


def test_which_way_round_the_second_photograph_is_has_to_be_shown():
    tour, scenes = marked_home()
    scenes["dining"].passages = [p for p in scenes["dining"].passages if p.kind != "open_boundary"]
    scenes["dining"].windows = []
    photoplan.rebuild(tour)
    assert any("«پذیرایی (۲)» رو به کدام طرف" in g.text for g in checklist.check(tour))


def test_a_circle_of_rooms_closes():
    """Four rooms round a courtyard-less square, each tapped a little wrong. The
    error must be shared, not left standing in the last door."""
    def ring(stretch: float) -> tuple[Tour, list[Scene]]:
        tour = Tour(edit_id="x" * 12, camera_height_m=1.0)
        rooms = [photo(tour, f"اتاق {i}") for i in range(4)]
        for i, room in enumerate(rooms):
            wide = 2.0 + (stretch if i == 0 else 0)
            edit.set_shape(tour, room, [(wide, -2), (wide, 2), (-2, 2), (-2, -2)], .8)
        for a, b, yaw in ((0, 1, 90), (1, 2, 180), (2, 3, -90), (3, 0, 0)):
            edit.mark_passage(tour, rooms[a], rooms[b].id, yaw, "swing_door")
            edit.mark_passage(tour, rooms[b], rooms[a].id, yaw + 180, "swing_door")
        return tour, rooms

    _, exact = ring(0.0)
    assert exact[2].x - exact[0].x == pytest.approx(4.12, abs=.01)
    assert exact[2].y - exact[0].y == pytest.approx(4.12, abs=.01)
    tour, bent = ring(0.4)
    # Forty centimetres too many on one side of the circle, a quarter per door.
    assert bent[1].x - bent[0].x == pytest.approx(4.52 - 0.1, abs=.02)
    assert bent[2].x - bent[3].x == pytest.approx(4.12 + 0.1, abs=.02)


def test_a_door_marked_from_one_side_says_which_photograph_to_go_to():
    tour = Tour(edit_id="x" * 12)
    hall, bath = photo(tour, "راهرو"), photo(tour, "حمام")
    for scene in (hall, bath):
        edit.set_shape(tour, scene, [(1, -1), (1, 1), (-1, 1), (-1, -1)], .8)
    edit.mark_passage(tour, hall, bath.id, 90, "swing_door")
    assert hall.x is not None and bath.x is None
    gap = next(g for g in checklist.check(tour) if "در «حمام» هم" in g.text)
    assert gap.space_id == bath.id
    # The arrow does not wait for the plan.
    assert [a.to for a in geometry.arrows(tour, hall)] == [bath.id]
    edit.mark_passage(tour, bath, hall.id, 0, "swing_door")
    assert bath.x is not None and checklist.check(tour) == []


def test_rooms_on_top_of_each_other_are_pointed_out():
    tour = Tour(edit_id="x" * 12)
    hall, a, b = photo(tour, "راهرو"), photo(tour, "حمام"), photo(tour, "انباری")
    for scene in (hall, a, b):
        edit.set_shape(tour, scene, [(1, -1), (1, 1), (-1, 1), (-1, -1)], .8)
    for scene, yaw in ((a, 80), (b, 100)):  # two doors in one wall, both to 3 m rooms
        edit.mark_passage(tour, hall, scene.id, yaw, "swing_door")
        edit.mark_passage(tour, scene, hall.id, 0, "swing_door")
    assert any("روی هم افتاده" in g.text for g in checklist.check(tour))


def test_a_phone_panorama_gets_arrows_and_no_plan():
    tour = Tour(edit_id="x" * 12)
    sweep = dict(sweep=True, hfov=200.0, pitch_min=-30.0, pitch_max=30.0)
    a, b = photo(tour, "پذیرایی", **sweep), photo(tour, "راهرو", **sweep)
    assert not a.measurable
    edit.mark_passage(tour, a, b.id, 40, "swing_door")
    edit.mark_passage(tour, b, a.id, -70, "swing_door")
    assert tour.plan is None
    sent = view.payload(tour, lambda name: name)
    assert [(k["to"], k["yaw"]) for k in sent["scenes"][0]["links"]] == [(b.id, 40)]
    # Out of the door you came in by, facing away from it.
    assert sent["scenes"][0]["links"][0]["arrive"] == 110
    assert any("پانورامای گوشی نقشه درنمی‌آید" in g.text for g in checklist.check(tour))


@pytest.mark.parametrize("hfov, down, enough", [
    (360.0, -90.0, True),    # a 360° camera
    (360.0, -65.0, True),    # a phone app's sphere, open under the photographer
    (360.0, -40.0, False),   # round the horizon only: no floor to speak of
    (240.0, -90.0, False),   # part of the way round
])
def test_a_sphere_made_with_a_phone_can_be_measured(hfov, down, enough):
    scene = photo(Tour(edit_id="x" * 12), hfov=hfov, pitch_min=down, pitch_max=-down)
    assert scene.measurable is enough


def test_the_height_of_the_lens_scales_everything_and_moves_nothing():
    tour, scenes = marked_home()
    before = [(a.to, round(a.yaw)) for a in geometry.arrows(tour, scenes["hall"])]
    area = photoplan.floor_area(tour.plan)
    edit.set_camera_height(tour, 1.65)
    assert photoplan.floor_area(tour.plan) == pytest.approx(area * 1.21, rel=.01)
    assert [(a.to, round(a.yaw)) for a in geometry.arrows(tour, scenes["hall"])] == before
    edit.set_camera_height(tour, 150)  # centimetres, typed where metres go
    assert tour.camera_height_m == edit.CAMERA_HEIGHTS_M[1]


def test_a_balcony_is_not_floor_area():
    tour, scenes = marked_home()
    total = sum(r.area_sqm for r in tour.plan.rooms)
    balcony = tour.plan.room(scenes["balcony"].room_id)
    assert balcony.type == "balcony"
    assert photoplan.floor_area(tour.plan) == pytest.approx(total - balcony.area_sqm, abs=.1)


@pytest.mark.parametrize("outline", [
    [(1, 1), (2, 1), (2, 2), (1, 2)],          # the camera is not in it
    [(1, -1), (-1, 1)],                        # not a room
    [(float("nan"), 0), (1, 1), (-1, 1), (0, -1)],
    [(90, -90), (90, 90), (-90, 90), (-90, -90)],
])
def test_an_outline_that_cannot_be_a_room_is_refused(outline):
    tour = Tour(edit_id="x" * 12)
    assert not edit.set_shape(tour, photo(tour), outline, .8)
    assert tour.plan is None


def test_a_removed_photograph_takes_its_room_and_its_doors_with_it():
    tour, scenes = marked_home()
    edit.remove_scene(tour, scenes["bath"])
    assert all(r.name != "حمام" for r in tour.plan.rooms)
    assert all(p.to != scenes["bath"].id for s in tour.scenes for p in s.passages)
    edit.remove_scene(tour, scenes["living"])  # the one its room was shaped by
    assert scenes["dining"].same_room is None


def test_a_surveyed_plan_is_never_redrawn():
    tour = Tour(edit_id="x" * 12, plan=snapshot(*surveyed_flat()))
    before = tour.plan.model_dump()
    scene = photo(tour, room_id="h", heading=10.0)
    photoplan.rebuild(tour)
    assert tour.plan.model_dump() == before and scene.heading == 10.0


def test_a_room_name_cannot_write_into_the_drawing():
    tour = Tour(edit_id="x" * 12)
    edit.set_shape(tour, photo(tour, "</text><script>x</script>"),
                   [(2, -2), (2, 2), (-2, 2), (-2, -2)], .8)
    assert "<script" not in tour.plan.svg


@pytest.mark.parametrize("label, kind", [
    ("اتاق خواب مهمان", "bedroom"), ("حمام", "bathroom"), ("بالکن", "balcony"), ("اتاق بازی", "other"),
    (None, "other"),
])
def test_what_kind_of_room_a_name_is_for(label, kind):
    assert photoplan.type_of(label) == kind


# --- ordinary photographs ---------------------------------------------------------


def test_an_ordinary_photograph_is_shrunk_and_cleaned(tmp_path):
    exif = Image.Exif()
    exif[0x010F] = "SomePhone"
    key, width, height = images.ingest_picture(picture(4000, 3000, exif=exif), tmp_path)
    assert (width, height) == (1600, 1200)
    for path in tmp_path.iterdir():
        assert b"SomePhone" not in path.read_bytes()
    with Image.open(tmp_path / f"{key}-thumb.jpg") as thumb:
        assert thumb.size == images.THUMB


def test_pictures_are_sent_in_the_order_of_the_rooms():
    tour, scenes = marked_home()
    edit.add_picture(tour, scenes["bath"], ("a" * 20, 1600, 1200))
    edit.add_picture(tour, scenes["foyer"], ("b" * 20, 1600, 1200))
    sent = view.payload(tour, lambda name: name)["pictures"]
    assert [p["scene"] for p in sent] == [scenes["foyer"].id, scenes["bath"].id]
    edit.remove_scene(tour, scenes["bath"])
    assert [p.scene for p in tour.pictures] == [scenes["foyer"].id]


def test_pictures_and_tours_can_share_an_image_and_neither_loses_it(tmp_path):
    store = TourStore(tmp_path)
    tour = store.create(Tour(edit_id=""))
    scene = photo(tour)
    shot = images.ingest_picture(picture(2000, 1500), store.images(tour))
    first, second = edit.add_picture(tour, scene, shot), edit.add_picture(tour, scene, shot)
    store.forget_image(tour, edit.remove_picture(tour, first.id))
    assert store.image(tour, f"{shot[0]}-1600.jpg")
    store.forget_image(tour, edit.remove_picture(tour, second.id))
    assert store.image(tour, f"{shot[0]}-1600.jpg") is None
