"""The virtual tour, everywhere but in a browser.

The claim worth testing hardest is the geometric one, because it is the claim a
buyer would catch: an arrow named «آشپزخانه» has to point at the kitchen. So the
arrows are checked against directions worked out by hand on a flat small enough
to do that for, rather than against whatever the code produced last time.

After that comes who may see what. A tour is the first thing in this project
that is sent to strangers.
"""

from __future__ import annotations

import io
import json
import math

import pytest
from PIL import Image, ImageDraw

from floorplan_analysis.survey.layout import Layout, Rect, _resolve
from floorplan_analysis.survey.model import (
    SurveyConnection,
    SurveyDraft,
    SurveySpace,
    WindowGroup,
)
from floorplan_analysis.tour import checklist, edit, geometry, images, view
from floorplan_analysis.tour.model import Scene, Tour
from floorplan_analysis.tour.plan import snapshot
from floorplan_analysis.tour.store import TourStore, view_id_of

# A row of three rooms, four metres square, west to east. The hall is in the
# middle; its door to the bedroom is a door, and to the kitchen there is no wall.
#
#        0        4        8        12
#      0 ┌────────┬────────┬────────┐
#        │ kitchen    hall |  bedroom
#      4 └────────┴────────┴────────┘


def flat() -> tuple[SurveyDraft, Layout]:
    draft = SurveyDraft(north_known=True)
    for space_id, type_ in (("k", "kitchen"), ("h", "hall"), ("b", "bedroom")):
        draft.spaces.append(SurveySpace(id=space_id, type=type_, width_m=4, length_m=4))
    draft.spaces[2].windows = [WindowGroup(wall="south", count=1)]
    draft.connections = [
        SurveyConnection(from_id="h", to_id="k", kind="open_boundary"),
        SurveyConnection(from_id="h", to_id="b", kind="swing_door"),
    ]
    rooms = {"k": Rect(0, 0, 4, 4), "h": Rect(4, 0, 8, 4), "b": Rect(8, 0, 12, 4)}
    realized, unrealized = _resolve(draft, rooms)
    assert not unrealized
    return draft, Layout(envelope=Rect(0, 0, 12, 4), rooms=rooms, realized=realized)


def shot(scene_id: str, room: str | None, **fields) -> Scene:
    return Scene(id=scene_id, room_id=room, image="0" * 20, sizes=[1024, 4096], **fields)


@pytest.fixture
def tour() -> Tour:
    return Tour(edit_id="secret-edit-id", plan=snapshot(*flat()))


def pointing(tour: Tour, scene: Scene) -> dict[str, int]:
    return {a.to: round(a.yaw) for a in geometry.arrows(tour, scene)}


# --- which way things are -----------------------------------------------------


@pytest.mark.parametrize("target, expected", [
    ((0, -1), 0), ((1, 0), 90), ((0, 1), 180), ((-1, 0), -90),
])
def test_bearings_run_clockwise_from_the_top_of_the_sheet(target, expected):
    assert geometry.bearing((0, 0), target) == pytest.approx(expected)


def test_arrows_point_at_the_rooms_they_name(tour):
    # Facing north in the hall: kitchen on the left, bedroom on the right.
    tour.scenes = [
        shot("p1", "h", heading=0), shot("p2", "k", heading=0), shot("p3", "b", heading=0),
    ]
    assert pointing(tour, tour.scenes[0]) == {"p2": -90, "p3": 90}
    # And back again from either side.
    assert pointing(tour, tour.scenes[1]) == {"p1": 90}
    assert pointing(tour, tour.scenes[2]) == {"p1": -90}


def test_turning_the_camera_turns_every_arrow_with_it(tour):
    tour.scenes = [shot("p1", "h", heading=90), shot("p2", "k"), shot("p3", "b")]
    assert pointing(tour, tour.scenes[0]) == {"p2": -180, "p3": 0} or (
        pointing(tour, tour.scenes[0]) == {"p2": 180, "p3": 0}
    )


def test_one_landmark_is_enough_to_place_every_arrow(tour):
    """What the agent actually does: put the cross on a door and say which."""
    tour.scenes = [shot("p1", "h"), shot("p2", "k"), shot("p3", "b")]
    hall = tour.scenes[0]
    assert geometry.arrows(tour, hall) == []

    door = next(m for m in geometry.landmarks(tour, hall) if "اتاق خواب" in m.label)
    # The bedroom door shows up 30° right of the middle of the photograph.
    assert edit.align(tour, hall, door.id, 30)
    assert pointing(tour, hall) == {"p2": -150, "p3": 30}


def test_a_room_nobody_photographed_is_walked_through(tour):
    """Skipping the hall must not cut the flat in two."""
    tour.scenes = [shot("p1", "k", heading=0), shot("p2", "b", heading=0)]
    # Out of the kitchen towards the hall, which is where the bedroom is reached.
    assert pointing(tour, tour.scenes[0]) == {"p2": 90}
    assert geometry.unreachable(tour) == []


def test_two_photographs_in_one_room_point_at_each_other(tour):
    tour.scenes = [
        shot("p1", "h", heading=0, x=5, y=2), shot("p2", "h", heading=0, x=7, y=2),
    ]
    assert pointing(tour, tour.scenes[0]) == {"p2": 90}
    assert pointing(tour, tour.scenes[1]) == {"p1": -90}


def test_arrows_through_the_same_door_do_not_sit_on_each_other(tour):
    arrows = [geometry.Arrow(str(i), yaw, -20, "plan") for i, yaw in enumerate((10, 11, 178, -179))]
    geometry._spread(arrows)
    yaws = sorted(a.yaw for a in arrows)
    gaps = [(b - a) % 360 for a, b in zip(yaws, yaws[1:] + yaws[:1])]
    assert min(gaps) >= geometry.MIN_SEPARATION_DEG - 0.01


def test_a_hand_placed_arrow_beats_the_plan_and_can_be_given_back(tour):
    tour.scenes = [shot("p1", "h", heading=0), shot("p2", "k"), shot("p3", "b")]
    hall = tour.scenes[0]
    edit.place_link(tour, hall, "p3", 40, -10)
    assert pointing(tour, hall)["p3"] == 40

    edit.remove_link(hall, "p3")
    assert "p3" not in pointing(tour, hall)

    edit.restore_link(hall, "p3")
    assert pointing(tour, hall)["p3"] == 90


def test_moving_a_photograph_to_another_room_forgets_which_way_it_faced(tour):
    tour.scenes = [shot("p1", "h", heading=45, x=5, y=1)]
    edit.set_room(tour, tour.scenes[0], "b")
    assert (tour.scenes[0].heading, tour.scenes[0].x) == (None, None)


def test_deleting_a_photograph_leaves_no_arrow_to_nowhere(tour):
    tour.scenes = [shot("p1", "h", heading=0), shot("p2", "k"), shot("p3", "b")]
    edit.place_link(tour, tour.scenes[0], "p2", 0, 0)
    tour.start = "p2"
    edit.remove_scene(tour, tour.scenes[1])
    assert pointing(tour, tour.scenes[0]) == {"p3": 90}
    assert tour.start_scene().id == "p1"


# --- photographs --------------------------------------------------------------


def picture(width: int, height: int, **save) -> bytes:
    out = io.BytesIO()
    image = Image.linear_gradient("L").resize((width, height)).convert("RGB")
    image.save(out, "JPEG", **save)
    return out.getvalue()


def test_a_full_sphere_comes_out_at_every_size_it_can_fill(tmp_path):
    result = images.ingest(picture(5760, 2880), tmp_path)
    assert (result.hfov, result.sizes, result.sweep) == (360, [1024, 4096], False)
    for width in result.sizes:
        with Image.open(tmp_path / f"{result.key}-{width}.jpg") as image:
            assert image.size == (width, width // 2)


def test_where_the_home_is_does_not_travel_with_the_photograph(tmp_path):
    exif = Image.Exif()
    exif.get_ifd(0x8825).update({1: "N", 2: (35.0, 45.0, 0.0), 3: "E", 4: (51.0, 22.0, 0.0)})
    exif[0x010F] = "SomePhone"
    data = picture(4096, 2048, exif=exif, comment=b"35.75N 51.41E")
    with Image.open(io.BytesIO(data)) as before:
        assert before.getexif().get_ifd(0x8825)  # it really was in there

    images.ingest(data, tmp_path)
    for path in tmp_path.iterdir():
        assert b"SomePhone" not in path.read_bytes()
        assert b"51.41E" not in path.read_bytes()
        with Image.open(path) as after:
            assert not after.getexif() and "xmp" not in after.info


def test_a_phone_sweep_becomes_part_of_a_sphere(tmp_path):
    full_turn = images.ingest(picture(9000, 1820), tmp_path)
    assert full_turn.sweep and full_turn.hfov == pytest.approx(360, abs=5)
    half = images.ingest(picture(4500, 1820), tmp_path)
    assert half.hfov == pytest.approx(180, abs=3)
    # Upright phone, 65° tall: that much above and below the horizon, no more.
    assert half.pitch_max == pytest.approx(32.5, abs=1) == -half.pitch_min


def test_a_sweep_keeps_straight_things_level(tmp_path):
    """The horizon of the cylinder has to land on the horizon of the sphere."""
    image = Image.new("RGB", (6000, 1600), "white")
    image.paste("black", (0, 795, 6000, 805))
    out = io.BytesIO()
    image.save(out, "PNG")
    result = images.ingest(out.getvalue(), tmp_path)
    with Image.open(tmp_path / f"{result.key}-4096.jpg") as sphere:
        column = [sphere.convert("L").getpixel((2048, y)) for y in range(700, 1348)]
    darkest = 700 + column.index(min(column))
    assert darkest == pytest.approx(1024, abs=3)


def test_a_photo_sphere_says_which_piece_it_is(tmp_path):
    xmp = (
        '<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:Description '
        'GPano:FullPanoWidthPixels="8000" GPano:FullPanoHeightPixels="4000" '
        'GPano:CroppedAreaImageWidthPixels="4000" GPano:CroppedAreaImageHeightPixels="2000" '
        'GPano:CroppedAreaLeftPixels="2000" GPano:CroppedAreaTopPixels="1000" '
        'GPano:PoseHeadingDegrees="120"/></x:xmpmeta>'
    ).encode()
    result = images.ingest(picture(4000, 2000, xmp=xmp), tmp_path)
    assert result.hfov == 180
    assert (result.pitch_min, result.pitch_max) == (-45, 45)
    assert result.compass == 120


def _two_circles(background: int = 0) -> Image.Image:
    image = Image.new("RGB", (4096, 2048), (background,) * 3)
    draw = ImageDraw.Draw(image)
    for left in (0, 2048):
        draw.ellipse([left + 20, 20, left + 2028, 2028], fill=(150, 140, 120))
    return image


def test_a_cameras_raw_file_is_not_mistaken_for_a_sphere(tmp_path):
    """It has the right proportions, and every wall in it would be nonsense."""
    out = io.BytesIO()
    _two_circles().save(out, "JPEG")
    with pytest.raises(images.BadPanorama, match="فایل خام"):
        images.ingest(out.getvalue(), tmp_path)


@pytest.mark.parametrize("shade", [2, 30, 240])
def test_a_dark_room_is_not_mistaken_for_a_raw_file(tmp_path, shade):
    out = io.BytesIO()
    room = Image.new("RGB", (4096, 2048), (shade,) * 3)
    ImageDraw.Draw(room).rectangle([1500, 700, 2600, 1300], fill=(230, 220, 200))  # a lit window
    room.save(out, "JPEG")
    assert images.ingest(out.getvalue(), tmp_path).hfov == 360


def test_photo_sphere_metadata_that_cannot_be_true_is_refused(tmp_path):
    """The numbers come from the file, and one of them sizes an image in memory."""
    xmp = (
        '<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:Description '
        'GPano:FullPanoWidthPixels="8000" GPano:FullPanoHeightPixels="900000000" '
        'GPano:CroppedAreaImageHeightPixels="900000000"/></x:xmpmeta>'
    ).encode()
    with pytest.raises(images.BadPanorama):
        images.ingest(picture(4000, 2000, xmp=xmp), tmp_path)


def test_the_cameras_compass_is_used_only_when_the_plan_knows_north(tour):
    panorama = images.Panorama("a" * 20, [1024], 360, -90, 90, False, compass=200.0)
    assert edit.add_photo(tour, panorama, room_id="h").heading == -160
    tour.plan.north_known = False
    assert edit.add_photo(tour, panorama, room_id="k").heading is None


@pytest.mark.parametrize("data, says", [
    (picture(4000, 3000), "عکس معمولی"),
    (picture(1200, 600), "۲۰۰۰ پیکسل"),
    (b"not a picture", "JPEG"),
    (picture(4096, 2048)[:9000], "ناقص"),
])
def test_a_useless_upload_is_refused_with_a_reason(data, says, tmp_path):
    with pytest.raises(images.BadPanorama, match=says):
        images.ingest(data, tmp_path)


# --- what is missing ----------------------------------------------------------


def said(tour: Tour) -> str:
    return "\n".join(gap.text for gap in checklist.check(tour))


def test_the_checklist_sends_the_agent_to_the_right_photograph(tour):
    assert checklist.check(tour)[0].severity == "blocker"

    tour.scenes = [shot("p1", "h", heading=0), shot("p2", "k")]
    gaps = {gap.space_id: gap.text for gap in checklist.check(tour)}
    assert "جهت عکس" in gaps["p2"]
    assert "از «اتاق خواب» عکسی نیست" in said(tour)


def test_a_finished_tour_has_nothing_left_to_say(tour):
    tour.scenes = [shot(f"p{i}", room, heading=0) for i, room in enumerate("hkb", 1)]
    assert checklist.check(tour) == []


# --- what is sent -------------------------------------------------------------


def test_nothing_public_contains_the_edit_id(tour):
    tour.scenes = [shot("p1", "h", heading=0), shot("p2", "k")]
    sent = json.dumps(view.payload(tour, lambda name: name))
    page = view.page(tour, lambda n: n, static="/s", share="https://x/v/1", picture=None)
    assert tour.edit_id not in sent and tour.edit_id not in page
    assert view_id_of(tour.edit_id) != tour.edit_id


def test_a_title_cannot_break_out_of_the_page(tour):
    tour.title = '</script><script>alert(1)</script>"\u2028'
    tour.scenes = [shot("p1", None, label="</script><img src=x>")]
    page = view.page(tour, lambda n: n, static="/s", share="https://x/v/1", picture=None)
    assert "<script>alert" not in page and "<img" not in page


def test_the_plan_in_a_tour_is_for_looking_at(tour):
    svg = tour.plan.svg
    assert 'data-room="h"' in svg
    assert "<a " not in svg and "handle" not in svg and "incomplete" not in svg


def test_two_bedrooms_get_two_names():
    draft = SurveyDraft(spaces=[
        SurveySpace(id="s01", type="bedroom", is_master=True),
        SurveySpace(id="s02", type="bedroom"), SurveySpace(id="s03", type="bedroom"),
    ])
    names = [room.name for room in snapshot(draft).rooms]
    assert names == ["اتاق خواب اصلی", "اتاق خواب ۱", "اتاق خواب ۲"]


def test_a_tour_survives_the_disk(tour, tmp_path):
    store = TourStore(tmp_path)
    saved = store.create(tour, title="خانه")
    assert store.by_edit_id(saved.edit_id) == saved
    assert store.by_view_id(view_id_of(saved.edit_id)) == saved
    # The public id is not itself a key to anything.
    assert store.by_edit_id(view_id_of(saved.edit_id)) is None
    assert store.by_view_id("../../etc/passwd") is None


def test_an_exported_tour_needs_nothing_from_anywhere(tour, tmp_path):
    store = TourStore(tmp_path)
    tour = store.create(tour)
    scene = edit.add_photo(tour, images.ingest(picture(4096, 2048), store.images(tour)), room_id="h")
    store.save(tour)
    page = view.export(tour, store)
    assert "FpaTour" in page and page.count("data:image/jpeg;base64,") == 3
    assert "http://" not in page.replace("http://www.w3.org/2000/svg", "") and "src=\"/" not in page
    assert scene.image not in page


def test_the_solver_agrees_with_the_hand_drawn_flat():
    """`snapshot` with no layout runs the real one, doors and all."""
    draft, _ = flat()
    plan = snapshot(draft)
    assert {(d.a, d.b) for d in plan.doors} == {("h", "k"), ("h", "b")}
    for door in plan.doors:
        for room in (plan.room(door.a), plan.room(door.b)):
            assert room.x0 - 1e-6 <= door.x <= room.x1 + 1e-6
            assert room.y0 - 1e-6 <= door.y <= room.y1 + 1e-6
    assert math.isfinite(plan.windows[0].x)
