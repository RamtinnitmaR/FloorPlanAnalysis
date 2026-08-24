"""Phase 6: the canvas — the map drives the questions.

The linear web wizard this replaces asked a fixed sequence. Here the map is the
interface: tapping a room asks that room's outstanding questions, in whatever
order the visitor moves through the flat.

The claim worth testing hardest is not that the pages render. It is that the
canvas and the terminal ask the *same questions with the same effects*, because
they now genuinely differ in order and `questions.py` is the only thing keeping
them honest. The last test in this file is that.
"""

from __future__ import annotations

import json
import re

import pytest

pytest.importorskip("fastapi")

from fastapi.testclient import TestClient  # noqa: E402

from floorplan_analysis.survey import questions  # noqa: E402
from floorplan_analysis.survey.model import SurveyDraft  # noqa: E402
from floorplan_analysis.survey.web.app import create_app  # noqa: E402


@pytest.fixture
def client(tmp_path):
    with TestClient(create_app(tmp_path / "drafts")) as test_client:
        yield test_client


def _new(client) -> str:
    response = client.post("/start", data={}, follow_redirects=False)
    return response.headers["location"].rsplit("/", 1)[-1]


def _draft(client, draft_id: str) -> SurveyDraft:
    return SurveyDraft.model_validate(
        json.loads(client.get(f"/p/{draft_id}/draft.json").text)
    )


def _add(client, draft_id: str, space_type: str, **extra):
    return client.post(
        f"/p/{draft_id}/add",
        data={"space_type": space_type, **extra},
        follow_redirects=False,
    )


def _answer(client, draft_id: str, group: str, room: str | None = None, **values):
    data = {"group": group, **values}
    if room:
        data["room"] = room
    return client.post(f"/p/{draft_id}/answer", data=data, follow_redirects=False)


# --- the map -----------------------------------------------------------------


def test_a_new_plan_starts_with_an_empty_map(client):
    page = client.get(f"/p/{_new(client)}").text
    assert "هنوز فضایی ثبت نشده" in page
    assert "<svg" in page


def test_adding_a_room_puts_it_on_the_map_and_selects_it(client):
    draft_id = _new(client)
    response = _add(client, draft_id, "foyer")

    assert response.headers["location"].endswith("?room=s01")
    page = client.get(f"/p/{draft_id}?room=s01").text
    assert 'href="?room=s01"' in page
    assert "ورودی" in page


def test_the_first_room_becomes_the_front_door(client):
    """Four scoring signals key off the front entry, so it is not left to chance."""
    draft_id = _new(client)
    _add(client, draft_id, "reception")
    assert _draft(client, draft_id).entry_id("front") == "s01"


def test_every_room_on_the_map_is_a_link(client):
    draft_id = _new(client)
    _add(client, draft_id, "foyer")
    _add(client, draft_id, "bedroom", from_id="s01", opening="swing_door")

    page = client.get(f"/p/{draft_id}").text
    assert 'href="?room=s01"' in page
    assert 'href="?room=s02"' in page


def test_selecting_a_room_shows_that_room_s_questions(client):
    """The heart of it: the questions follow wherever the visitor taps."""
    draft_id = _new(client)
    _add(client, draft_id, "foyer")
    _add(client, draft_id, "bedroom", from_id="s01", opening="swing_door")

    # The question text, not the phrase: "کمد دیواری" is also a room type in
    # the add-a-room dropdown, which is on every page.
    wardrobe = "کمد دیواری توکار دارد"

    assert wardrobe in client.get(f"/p/{draft_id}?room=s02").text
    assert wardrobe not in client.get(f"/p/{draft_id}?room=s01").text


def test_going_back_to_an_earlier_room_asks_what_it_still_owes(client):
    """Not possible in the linear wizard: the visitor had already moved past."""
    draft_id = _new(client)
    _add(client, draft_id, "foyer")
    _add(client, draft_id, "bedroom", from_id="s01", opening="swing_door")
    _answer(client, draft_id, "size_method", room="s02", method="measured")
    _answer(client, draft_id, "size_measured", room="s02", width="3", length="4")

    # Back to the foyer, which was never measured.
    page = client.get(f"/p/{draft_id}?room=s01").text
    assert "اندازه" in page
    _answer(client, draft_id, "size_method", room="s01", method="estimated")
    _answer(client, draft_id, "size_area", room="s01", area="4")

    assert _draft(client, draft_id).by_id("s01").area_sqm == 4.0


def test_an_unknown_plan_goes_home(client):
    response = client.get("/p/nope", follow_redirects=False)
    assert response.status_code == 303


def test_a_draft_id_cannot_walk_out_of_the_store(client):
    assert client.get("/p/..%2F..%2Fetc", follow_redirects=False).status_code in (303, 404)


# --- answering ---------------------------------------------------------------


def test_a_size_is_recorded_in_two_steps(client):
    """`provenance` carries which follow-up is owed, so nothing is held in memory."""
    draft_id = _new(client)
    _add(client, draft_id, "bedroom")

    _answer(client, draft_id, "size_method", room="s01", method="measured")
    assert _draft(client, draft_id).by_id("s01").provenance == "measured"

    _answer(client, draft_id, "size_measured", room="s01", width="3.5", length="4.2")
    space = _draft(client, draft_id).by_id("s01")
    assert (space.width_m, space.length_m) == (3.5, 4.2)


def test_windows_are_recorded_with_their_walls_and_counts(client):
    draft_id = _new(client)
    _add(client, draft_id, "bedroom")
    _answer(
        client, draft_id, "windows", room="s01",
        has_window="yes", walls=["south", "east"], count_south="2", count_east="1",
    )

    space = _draft(client, draft_id).by_id("s01")
    assert {(w.wall, w.count) for w in space.windows} == {("south", 2), ("east", 1)}
    assert space.exterior_walls == ["east", "south"]
    assert space.envelope_checked is True


def test_answering_no_windows_still_counts_as_looked(client):
    """"No windows" and "not asked" must not be the same empty list."""
    draft_id = _new(client)
    _add(client, draft_id, "bathroom")
    _answer(client, draft_id, "windows", room="s01", has_window="no")

    space = _draft(client, draft_id).by_id("s01")
    assert space.windows == []
    assert space.envelope_checked is True


def test_persian_digits_are_accepted_in_a_number_field(client):
    draft_id = _new(client)
    _add(client, draft_id, "bedroom")
    _answer(client, draft_id, "size_method", room="s01", method="estimated")
    _answer(client, draft_id, "size_area", room="s01", area="۱۲٫۵")

    assert _draft(client, draft_id).by_id("s01").area_sqm == 12.5


def test_an_answered_room_offers_its_answers_for_editing(client):
    draft_id = _new(client)
    _add(client, draft_id, "bedroom")
    _answer(client, draft_id, "size_method", room="s01", method="estimated")
    _answer(client, draft_id, "size_area", room="s01", area="12")

    page = client.get(f"/p/{draft_id}?room=s01").text
    assert "اصلاح پاسخ‌های ثبت‌شده" in page


# --- corrections -------------------------------------------------------------


def test_pinning_moves_the_drawing_and_not_the_score(client):
    from floorplan_analysis.survey.score import score

    draft_id = _new(client)
    _add(client, draft_id, "foyer")
    _add(client, draft_id, "bedroom", from_id="s01", opening="swing_door")
    _answer(client, draft_id, "size_method", room="s02", method="measured")
    _answer(client, draft_id, "size_measured", room="s02", width="3", length="4")

    before = _draft(client, draft_id)
    client.post(
        f"/p/{draft_id}/pin", data={"space_id": "s02", "wall": "north"},
        follow_redirects=False,
    )
    after = _draft(client, draft_id)

    assert [h.space_id for h in after.layout_hints] == ["s02"]
    assert score(before).overall.score == score(after).overall.score


def test_the_arrangement_is_remembered_between_page_loads(client):
    draft_id = _new(client)
    for space_type in ("foyer", "reception", "kitchen", "bedroom"):
        _add(client, draft_id, space_type)

    client.get(f"/p/{draft_id}")
    assert _draft(client, draft_id).layout_order


# --- results -----------------------------------------------------------------


def test_the_report_page_scores_without_a_model_call(client):
    draft_id = _new(client)
    _add(client, draft_id, "bedroom")
    _answer(client, draft_id, "size_method", room="s01", method="estimated")
    _answer(client, draft_id, "size_area", room="s01", area="12")

    page = client.get(f"/p/{draft_id}/report").text
    assert "گزارش" in page
    assert "امتیاز" in page or "داده‌ی کافی" in page


def test_the_plan_png_is_a_png_or_a_readable_refusal(client):
    draft_id = _new(client)
    _add(client, draft_id, "bedroom")

    response = client.get(f"/p/{draft_id}/plan.png")
    if response.status_code == 503:
        assert "نصب نیست" in response.text or "پیدا نشد" in response.text
    else:
        assert response.content[:8] == b"\x89PNG\r\n\x1a\n"


# --- the map has to be readable, not just correct ----------------------------
#
# Everything below is a regression on one bug with three faces: the canvas drew
# the openings first and the walls over the top, so every door and every window
# was in the file and none of them could be seen.


def _svg(client, draft_id: str, room: str | None = None) -> str:
    suffix = f"?room={room}" if room else ""
    page = client.get(f"/p/{draft_id}{suffix}").text
    return re.search(r'<svg class="canvas".*?</svg>', page, re.S).group(0)


def _furnished(client) -> str:
    """A flat with a door and a window in it."""
    draft_id = _new(client)
    _add(client, draft_id, "reception")
    _add(client, draft_id, "bedroom", from_id="s01", opening="swing_door")
    for space in ("s01", "s02"):
        _answer(client, draft_id, "size_method", room=space, method="measured")
        _answer(client, draft_id, "size_measured", room=space, width="4", length="4")
    _answer(
        client, draft_id, "windows", room="s01",
        has_window="yes", walls=["south"], count_south="2",
    )
    return draft_id


def test_the_walls_are_drawn_after_every_room(client):
    """The bug itself: a wall drawn over an opening is a wall with no opening."""
    svg = _svg(client, _furnished(client))
    tags = [m.group(0) for m in re.finditer(r"<[a-z]+[^>]*>", svg)]

    last_room = max(i for i, tag in enumerate(tags) if tag.startswith("<a "))
    structure = next(i for i, tag in enumerate(tags) if 'class="structure"' in tag)
    assert structure > last_room


def test_the_openings_layer_takes_no_taps(client):
    """Otherwise the walls sit over the links and swallow taps meant for a room."""
    svg = _svg(client, _furnished(client))
    assert 'class="structure" pointer-events="none"' in svg
    assert svg.count('href="?room=') == 2


def test_a_doorway_is_a_gap_and_not_a_line_over_the_wall(client):
    """No wall segment may cross the middle of a door."""
    from floorplan_analysis.survey import layout as layout_mod
    from floorplan_analysis.survey.web import canvas as canvas_mod

    draft_id = _furnished(client)
    draft = _draft(client, draft_id)
    plan = layout_mod.build(draft)
    gap = layout_mod.sub_segment(plan.realized[0].segment, 0.5, 0.9)
    low, high = canvas_mod._span(gap)
    middle = (low + high) / 2

    svg = _svg(client, draft_id)
    for match in re.finditer(
        r'<line x1="([-\d.]+)" y1="([-\d.]+)" x2="([-\d.]+)" y2="([-\d.]+)" class="wall',
        svg,
    ):
        x1, y1, x2, y2 = (float(match.group(i)) for i in (1, 2, 3, 4))
        collinear = abs(x1 - gap.x0) < 1e-6 and abs(x2 - gap.x0) < 1e-6
        assert not (collinear and min(y1, y2) < middle < max(y1, y2)), (
            "a wall runs straight through the doorway"
        )


def test_a_window_is_a_symbol_rather_than_the_whole_wall(client):
    """Two windows on one wall have to read as two windows."""
    draft_id = _furnished(client)
    svg = _svg(client, draft_id)

    frames = re.findall(r'<rect x="[-\d.]+" y="[-\d.]+" width="([-\d.]+)" '
                        r'height="[-\d.]+" class="window"/>', svg)
    assert len(frames) == 2, "one frame per window, not one stroke per wall"
    # A window is 1.2m wide; the room is 4m, and the old code drew the lot.
    assert all(abs(float(width) - 1.2) < 0.01 for width in frames)


def test_a_window_with_nowhere_to_go_is_reported_rather_than_dropped(client):
    """The silent failure that made a flat look like it had no daylight."""
    draft_id = _new(client)
    for space_type in ("foyer", "reception", "kitchen", "bedroom"):
        _add(client, draft_id, space_type)
    # Every room claims a south window; the dissection cannot give them all one.
    for index in range(1, 5):
        _answer(
            client, draft_id, "windows", room=f"s{index:02d}",
            has_window="yes", walls=["south"], count_south="1",
        )

    from floorplan_analysis.survey import layout as layout_mod

    draft = _draft(client, draft_id)
    lost = layout_mod.build(draft).undrawn_windows(draft)
    assert lost, "this flat is meant to have a window the drawing cannot place"

    page = client.get(f"/p/{draft_id}?room={lost[0][0]}").text
    assert "جا نشد" in page
    assert "ببر به جبهه" in page


# --- the shape of the building -----------------------------------------------


def test_the_shape_question_waits_for_a_plan_to_have_a_shape(client):
    draft_id = _new(client)
    _add(client, draft_id, "foyer")
    _add(client, draft_id, "reception")
    assert "شکل کلی خانه" not in client.get(f"/p/{draft_id}").text

    _add(client, draft_id, "kitchen")
    assert "شکل کلی خانه" in client.get(f"/p/{draft_id}").text


def test_skipping_the_shape_question_still_answers_it(client):
    """Empty notches means "a rectangle" and "nobody asked" until this flag."""
    draft_id = _new(client)
    for space_type in ("foyer", "reception", "kitchen"):
        _add(client, draft_id, space_type)
    _answer(client, draft_id, "shape")

    draft = _draft(client, draft_id)
    assert draft.layout_shape_asked is True
    assert draft.layout_notches == []


def test_a_notched_corner_bites_a_hole_in_the_plan(client):
    from floorplan_analysis.survey import layout as layout_mod

    draft_id = _new(client)
    for space_type in ("foyer", "reception", "kitchen", "bedroom"):
        _add(client, draft_id, space_type)
    _answer(
        client, draft_id, "shape",
        shape="one_notch", corner="northeast", notch_size="medium",
    )

    draft = _draft(client, draft_id)
    plan = layout_mod.build(draft)
    envelope = plan.envelope

    assert len(plan.voids) == 1
    void = next(iter(plan.voids.values()))
    # A north-east corner, not a band down one side.
    assert abs(void.x1 - envelope.x1) < 1e-6 and abs(void.y0 - envelope.y0) < 1e-6
    assert void.width < envelope.width and void.height < envelope.height

    # The building does not reach into it, and the floor is still the floor.
    assert not any(
        r.x0 < void.x1 - 1e-6 and r.y1 > void.y0 + 1e-6
        and r.x1 > void.x0 + 1e-6 and r.y0 < void.y1 - 1e-6
        for r in plan.rooms.values()
    )
    assert sum(r.area for r in plan.rooms.values()) < envelope.area - 1.0


def test_a_wall_facing_a_notch_counts_as_an_outside_wall(client):
    """The point of the shape: more outside wall, so more windows can be drawn."""
    from floorplan_analysis.survey import layout as layout_mod

    draft_id = _new(client)
    for space_type in ("foyer", "reception", "kitchen", "bedroom"):
        _add(client, draft_id, space_type)
    _answer(
        client, draft_id, "shape",
        shape="one_notch", corner="northeast", notch_size="medium",
    )

    plan = layout_mod.build(_draft(client, draft_id))
    void = next(iter(plan.voids.values()))
    facing = [
        space_id
        for space_id, rect in plan.rooms.items()
        if abs(rect.y0 - void.y1) < 1e-6 and rect.x1 > void.x0 + 1e-6
    ]
    assert facing, "some room has to be under the notch"
    assert any(plan.exterior_runs(space_id, "north") for space_id in facing)


# --- drawing corrections may never touch the score ---------------------------


def test_the_shape_and_the_swing_move_the_drawing_and_not_the_score(client):
    """Same guarantee `layout_hints` has, extended to the two new corrections."""
    from floorplan_analysis.survey.score import score

    draft_id = _new(client)
    _add(client, draft_id, "foyer")
    _add(client, draft_id, "reception", from_id="s01", opening="swing_door")
    _add(client, draft_id, "bedroom", from_id="s02", opening="swing_door")
    for index in range(1, 4):
        room = f"s{index:02d}"
        _answer(client, draft_id, "size_method", room=room, method="measured")
        _answer(client, draft_id, "size_measured", room=room, width="3", length="4")
    before = _draft(client, draft_id)

    _answer(client, draft_id, "shape",
            shape="one_notch", corner="southwest", notch_size="large")
    _answer(client, draft_id, "swing_0", room="s01", swing_into="s01")
    after = _draft(client, draft_id)

    assert after.layout_notches and after.connections[0].swing_into == "s01"
    assert score(before).overall.score == score(after).overall.score


def test_the_answer_decides_which_room_the_leaf_sweeps_into(client):
    """The one thing a drawing can get backwards while still looking right."""
    from floorplan_analysis.survey import layout as layout_mod
    from floorplan_analysis.survey.web import canvas as canvas_mod

    draft_id = _furnished(client)

    def leaf_tip():
        draft = _draft(client, draft_id)
        plan = layout_mod.build(draft)
        openings = canvas_mod._collect(draft, plan)
        gap, kind, into = openings.doors[0]
        assert kind == "swing_door"
        return canvas_mod._door_symbol(gap, kind, into)[0]

    _answer(client, draft_id, "swing_0", room="s01", swing_into="s01")
    one_way = leaf_tip()
    _answer(client, draft_id, "swing_0", room="s01", swing_into="s02")
    the_other = leaf_tip()

    assert one_way != the_other, "the leaf is drawn the same way round either way"


def test_the_swing_question_is_never_in_the_way(client):
    """Optional by construction: it is not among what a room still owes."""
    draft_id = _new(client)
    _add(client, draft_id, "foyer")
    _add(client, draft_id, "bedroom", from_id="s01", opening="swing_door")

    outstanding = questions.outstanding(_draft(client, draft_id), "s02")
    assert not any(group.id.startswith("swing_") for group in outstanding)
    assert questions.door_groups(_draft(client, draft_id), "s02")


def test_an_opening_with_no_leaf_is_not_asked_which_way_it_swings(client):
    draft_id = _new(client)
    _add(client, draft_id, "kitchen")
    _add(client, draft_id, "reception", from_id="s01", opening="open_boundary")
    assert questions.door_groups(_draft(client, draft_id), "s02") == []


# --- dragging: the server half ------------------------------------------------
#
# What a finger does to the drawing is tested here; that a finger can do it at
# all is `test_survey_drag.py`, which drives a real browser.


def _flat(client, *space_types: str) -> str:
    draft_id = _new(client)
    for index, space_type in enumerate(space_types):
        _add(client, draft_id, space_type, **(
            {"from_id": f"s{index:02d}", "opening": "swing_door"} if index else {}
        ))
    for index in range(1, len(space_types) + 1):
        room = f"s{index:02d}"
        _answer(client, draft_id, "size_method", room=room, method="measured")
        _answer(client, draft_id, "size_measured", room=room, width="3", length="4")
    return draft_id


def _plan(client, draft_id: str):
    from floorplan_analysis.survey import layout as layout_mod

    return layout_mod.build(_draft(client, draft_id))


def test_every_wall_the_dissection_cut_gets_a_handle(client):
    """One cut per room bar the first: that is what a binary dissection is."""
    draft_id = _flat(client, "foyer", "reception", "kitchen", "bedroom")
    plan = _plan(client, draft_id)
    assert len(plan.handles) == len(plan.rooms) - 1

    svg = _svg(client, draft_id)
    for handle in plan.handles:
        assert f'data-cut="{handle.path}"' in svg
    assert 'class="handles"' in svg


def test_dragging_a_wall_moves_it_and_leaves_the_score_alone(client):
    from floorplan_analysis.survey.score import score

    draft_id = _flat(client, "foyer", "reception", "kitchen", "bedroom")
    before_plan = _plan(client, draft_id)
    before = _draft(client, draft_id)
    cut = before_plan.handles[0].path
    was = {i: r.area for i, r in before_plan.rooms.items()}

    client.post(f"/p/{draft_id}/nudge", data={"cut": cut, "fraction": "0.7"},
                follow_redirects=False)
    after_plan = _plan(client, draft_id)
    after = _draft(client, draft_id)

    assert after.layout_cuts == {cut: 0.7}
    assert any(abs(after_plan.rooms[i].area - was[i]) > 0.05 for i in was)
    # Still a dissection: no gaps, no overlaps, the same total.
    assert sum(r.area for r in after_plan.rooms.values()) == pytest.approx(
        sum(was.values()), rel=1e-6
    )
    assert score(before).overall.score == score(after).overall.score


def test_a_dragged_wall_cannot_squeeze_a_room_to_nothing(client):
    draft_id = _flat(client, "foyer", "reception", "kitchen", "bedroom")
    cut = _plan(client, draft_id).handles[0].path

    client.post(f"/p/{draft_id}/nudge", data={"cut": cut, "fraction": "0.999"},
                follow_redirects=False)
    plan = _plan(client, draft_id)
    assert min(r.area for r in plan.rooms.values()) > 0.5


def test_a_wall_that_is_not_there_is_not_recorded(client):
    """A cut path only means something inside one arrangement."""
    draft_id = _flat(client, "foyer", "reception", "kitchen")
    client.post(f"/p/{draft_id}/nudge", data={"cut": "0LLLLL", "fraction": "0.5"},
                follow_redirects=False)
    assert _draft(client, draft_id).layout_cuts == {}


def test_dragging_a_room_onto_another_trades_their_rectangles(client):
    from floorplan_analysis.survey.score import score

    draft_id = _flat(client, "foyer", "reception", "kitchen", "bedroom")
    before_plan = _plan(client, draft_id)
    before = _draft(client, draft_id)
    a, b = "s01", "s03"
    was_a, was_b = before_plan.rooms[a], before_plan.rooms[b]

    client.post(f"/p/{draft_id}/swap", data={"a": a, "b": b}, follow_redirects=False)
    after_plan = _plan(client, draft_id)

    assert after_plan.rooms[a] == was_b and after_plan.rooms[b] == was_a
    assert score(before).overall.score == score(_draft(client, draft_id)).overall.score


def test_a_hand_swap_outlasts_the_repair_pass(client):
    """`_repair` trades rectangles too. The person's trade has to win."""
    draft_id = _flat(client, "foyer", "reception", "kitchen", "bedroom", "bathroom")
    plan = _plan(client, draft_id)
    a, b = "s02", "s04"
    was_a, was_b = plan.rooms[a], plan.rooms[b]

    client.post(f"/p/{draft_id}/swap", data={"a": a, "b": b}, follow_redirects=False)
    after = _plan(client, draft_id)
    assert (after.rooms[a], after.rooms[b]) == (was_b, was_a)


def test_a_correction_freezes_the_arrangement(client):
    """Once somebody is arranging the flat, the solver stops rearranging it."""
    draft_id = _flat(client, "foyer", "reception", "kitchen", "bedroom")
    cut = _plan(client, draft_id).handles[0].path
    client.post(f"/p/{draft_id}/nudge", data={"cut": cut, "fraction": "0.6"},
                follow_redirects=False)

    settled = _plan(client, draft_id)
    _add(client, draft_id, "bathroom", from_id="s01", opening="swing_door")
    after = _plan(client, draft_id)

    assert _draft(client, draft_id).layout_cuts == {cut: 0.6}
    # The envelope grows with the new room, so positions are compared as
    # fractions of it — the same way `_displacement` does.
    def where(plan, space_id):
        rect, box = plan.rooms[space_id], plan.envelope
        cx, cy = rect.centre
        return ((cx - box.x0) / box.width, (cy - box.y0) / box.height)

    drift = max(
        abs(where(settled, i)[0] - where(after, i)[0])
        + abs(where(settled, i)[1] - where(after, i)[1])
        for i in settled.rooms
    )
    # Measured: 0.11 frozen against 1.02 unfrozen, where 1.02 is a room that
    # crossed the whole plan. The threshold sits between the two.
    assert drift < 0.25, "a frozen plan rearranged itself when a room was added"


@pytest.mark.parametrize("corner", ["northeast", "northwest", "southeast", "southwest"])
def test_a_wall_dragged_on_an_l_shaped_plan_still_moves(client, corner):
    """The freeze re-solves; the dragged wall has to survive that.

    A cut path names a node of one particular solution, and recording an edit
    stops the search — so the tree that drew the handle and the tree that reads
    the edit are built differently. Notched plans are where they could most
    easily diverge, since the strips move too.
    """
    draft_id = _flat(client, "foyer", "reception", "kitchen", "bedroom", "bathroom")
    _answer(client, draft_id, "shape",
            shape="one_notch", corner=corner, notch_size="medium")
    client.get(f"/p/{draft_id}")  # a page load pins the order, as a visit would

    plan = _plan(client, draft_id)
    cut = plan.handles[len(plan.handles) // 2].path
    was = {i: r.area for i, r in plan.rooms.items()}

    client.post(f"/p/{draft_id}/nudge", data={"cut": cut, "fraction": "0.75"},
                follow_redirects=False)

    assert _draft(client, draft_id).layout_cuts == {cut: 0.75}
    after = _plan(client, draft_id)
    assert any(abs(after.rooms[i].area - was[i]) > 0.05 for i in was), (
        "the wall was recorded as dragged but nothing moved"
    )


def test_the_drawing_can_be_handed_back_to_the_solver(client):
    draft_id = _flat(client, "foyer", "reception", "kitchen", "bedroom")
    cut = _plan(client, draft_id).handles[0].path
    client.post(f"/p/{draft_id}/nudge", data={"cut": cut, "fraction": "0.7"},
                follow_redirects=False)
    client.post(f"/p/{draft_id}/swap", data={"a": "s01", "b": "s02"},
                follow_redirects=False)
    assert "برگرداندن به چیدمان خودکار" in client.get(f"/p/{draft_id}").text

    client.post(f"/p/{draft_id}/reset-layout", data={}, follow_redirects=False)
    draft = _draft(client, draft_id)
    assert draft.layout_cuts == {} and draft.layout_swaps == []


def test_drag_corrections_are_not_read_by_the_compiler(client):
    from floorplan_analysis.survey import compile as compile_mod

    draft_id = _flat(client, "foyer", "reception", "kitchen", "bedroom")
    plain = compile_mod.compile_all(_draft(client, draft_id))

    cut = _plan(client, draft_id).handles[0].path
    client.post(f"/p/{draft_id}/nudge", data={"cut": cut, "fraction": "0.7"},
                follow_redirects=False)
    client.post(f"/p/{draft_id}/swap", data={"a": "s01", "b": "s03"},
                follow_redirects=False)
    dragged = compile_mod.compile_all(_draft(client, draft_id))

    assert [p.model_dump() for p in plain] == [p.model_dump() for p in dragged]


# --- shaping the building by hand ---------------------------------------------


def _l_shaped(client, corner: str = "northeast") -> str:
    draft_id = _flat(client, "foyer", "reception", "kitchen", "bedroom", "bathroom")
    _answer(client, draft_id, "shape",
            shape="one_notch", corner=corner, notch_size="medium")
    client.get(f"/p/{draft_id}")
    return draft_id


def test_a_rectangle_offers_no_corners_to_drag(client):
    """A control that provably cannot do anything is not shown.

    Moving the corners of a four-point rectangle leaves a rectangle, and the
    outline is scaled back to the surveyed floor area afterwards, so the drag
    could only ever be a no-op.
    """
    draft_id = _flat(client, "foyer", "reception", "kitchen", "bedroom")
    assert "data-corner=" not in _svg(client, draft_id)

    _answer(client, draft_id, "shape",
            shape="one_notch", corner="southwest", notch_size="medium")
    svg = _svg(client, draft_id)
    assert svg.count("data-corner=") == 6, "an L has six corners to pull"
    assert svg.count("data-wall=") == 6


def test_dragging_a_corner_reshapes_the_building(client):
    draft_id = _l_shaped(client)
    plan = _plan(client, draft_id)
    before = plan.normalized_outline()
    inner = next(
        index for index, (x, y) in enumerate(before)
        if 0.01 < x < 0.99 and 0.01 < y < 0.99
    )

    client.post(f"/p/{draft_id}/outline",
                data={"kind": "corner", "index": str(inner),
                      "position": "0.35,0.55"},
                follow_redirects=False)

    draft = _draft(client, draft_id)
    assert draft.layout_outline and draft.layout_outline != before
    assert len(draft.layout_outline) == 6, "the corner count must not change"


def test_reshaping_never_changes_how_much_floor_there_is(client):
    """The outline is a shape, not a size. The survey decides the metreage."""
    from floorplan_analysis.survey.score import score

    draft_id = _l_shaped(client)
    before_plan = _plan(client, draft_id)
    floor = sum(r.area for r in before_plan.rooms.values())
    before = _draft(client, draft_id)
    inner = next(
        index for index, (x, y) in enumerate(before_plan.normalized_outline())
        if 0.01 < x < 0.99 and 0.01 < y < 0.99
    )

    client.post(f"/p/{draft_id}/outline",
                data={"kind": "corner", "index": str(inner),
                      "position": "0.3,0.6"},
                follow_redirects=False)
    after_plan = _plan(client, draft_id)

    assert sum(r.area for r in after_plan.rooms.values()) == pytest.approx(floor)
    # The site rectangle grows to make room for a bigger bite; the flat does not.
    assert after_plan.envelope.area > before_plan.envelope.area
    assert score(before).overall.score == score(_draft(client, draft_id)).overall.score


def test_every_corner_of_a_dragged_outline_is_still_a_right_angle(client):
    draft_id = _l_shaped(client)
    plan = _plan(client, draft_id)
    inner = next(
        index for index, (x, y) in enumerate(plan.normalized_outline())
        if 0.01 < x < 0.99 and 0.01 < y < 0.99
    )
    client.post(f"/p/{draft_id}/outline",
                data={"kind": "corner", "index": str(inner),
                      "position": "0.42,0.61"},
                follow_redirects=False)

    points = _draft(client, draft_id).layout_outline
    for (x0, y0), (x1, y1) in zip(points, points[1:] + points[:1]):
        assert abs(x0 - x1) < 1e-9 or abs(y0 - y1) < 1e-9, "a diagonal wall"


def test_a_drag_that_folds_the_building_up_is_refused(client):
    """There is no nearest valid shape, so the plan is left exactly as it was."""
    draft_id = _l_shaped(client)
    plan = _plan(client, draft_id)
    inner = next(
        index for index, (x, y) in enumerate(plan.normalized_outline())
        if 0.01 < x < 0.99 and 0.01 < y < 0.99
    )
    client.post(f"/p/{draft_id}/outline",
                data={"kind": "corner", "index": str(inner),
                      "position": "0.999,0.999"},
                follow_redirects=False)

    assert _draft(client, draft_id).layout_outline == []


def test_dragging_an_outer_wall_moves_it(client):
    draft_id = _l_shaped(client)
    before = _plan(client, draft_id).normalized_outline()
    client.post(f"/p/{draft_id}/outline",
                data={"kind": "wall", "index": "1", "position": "0.62"},
                follow_redirects=False)
    assert _draft(client, draft_id).layout_outline not in ([], before)


# --- turning a room -----------------------------------------------------------


def test_turning_a_room_turns_it_and_the_one_beside_it(client):
    """The honest shape of "rotate 90°" in a dissection.

    A room's rectangle is a leaf whose proportions come from the chain of cuts
    above it, so no single one can be turned on its own without overlapping a
    neighbour or leaving a hole. Flipping the cut turns the pair, exactly.
    """
    from floorplan_analysis.survey.score import score

    draft_id = _flat(client, "foyer", "reception", "kitchen", "bedroom")
    before_plan = _plan(client, draft_id)
    before = _draft(client, draft_id)
    was = {i: (round(r.width, 3), round(r.height, 3))
           for i, r in before_plan.rooms.items()}
    cut = before_plan.cut_of("s02")
    assert cut is not None

    client.post(f"/p/{draft_id}/turn", data={"space_id": "s02"},
                follow_redirects=False)
    after_plan = _plan(client, draft_id)
    now = {i: (round(r.width, 3), round(r.height, 3))
           for i, r in after_plan.rooms.items()}

    assert _draft(client, draft_id).layout_axes.get(cut) in ("v", "h")
    turned = [i for i in was if was[i] != now[i]]
    assert "s02" in turned
    assert len(turned) == 2, "a cut has exactly two sides"
    # Still a dissection, and still the same flat.
    assert sum(r.area for r in after_plan.rooms.values()) == pytest.approx(
        sum(r.area for r in before_plan.rooms.values())
    )
    assert score(before).overall.score == score(_draft(client, draft_id)).overall.score


def test_turning_twice_puts_a_room_back(client):
    draft_id = _flat(client, "foyer", "reception", "kitchen", "bedroom")
    was = _plan(client, draft_id).rooms["s02"]

    for _ in range(2):
        client.post(f"/p/{draft_id}/turn", data={"space_id": "s02"},
                    follow_redirects=False)

    assert _plan(client, draft_id).rooms["s02"] == was


def test_a_room_with_no_cut_above_it_is_not_offered_a_turn(client):
    draft_id = _flat(client, "bedroom")
    assert _plan(client, draft_id).cut_of("s01") is None
    assert "چرخاندن ۹۰ درجه" not in client.get(f"/p/{draft_id}?room=s01").text


def test_shaping_and_turning_are_not_read_by_the_compiler(client):
    from floorplan_analysis.survey import compile as compile_mod

    draft_id = _l_shaped(client)
    plain = compile_mod.compile_all(_draft(client, draft_id))

    client.post(f"/p/{draft_id}/turn", data={"space_id": "s02"},
                follow_redirects=False)
    client.post(f"/p/{draft_id}/outline",
                data={"kind": "wall", "index": "1", "position": "0.62"},
                follow_redirects=False)
    shaped = compile_mod.compile_all(_draft(client, draft_id))

    assert [p.model_dump() for p in plain] == [p.model_dump() for p in shaped]


# --- the one invariant that keeps the two frontends honest -------------------


def test_the_canvas_and_the_terminal_ask_the_same_things_of_a_room(client):
    """Same room, same answers, same result — whatever order they were asked in.

    The two frontends no longer share a sequence, so the old "identical script"
    test could not survive. What still has to hold is that `questions.py` is the
    only definition of what a room owes and what an answer does: a bedroom
    filled in through the map and a bedroom filled in at a prompt must come out
    identical.
    """
    draft_id = _new(client)
    _add(client, draft_id, "bedroom")
    _answer(client, draft_id, "size_method", room="s01", method="measured")
    _answer(client, draft_id, "size_measured", room="s01", width="3", length="4")
    _answer(
        client, draft_id, "windows", room="s01",
        has_window="yes", walls=["south"], count_south="2",
    )
    _answer(client, draft_id, "fixture", room="s01", has_fixture="no")
    by_canvas = _draft(client, draft_id).by_id("s01")

    from .test_survey_wizard import ScriptedUI

    terminal_draft = SurveyDraft()
    questions.add_space(terminal_draft, "bedroom")
    questions.settle(terminal_draft)  # the canvas settles on every page load
    ui = ScriptedUI(["measured", 3.0, 4.0, True, ["south"], 2, False])
    for group_id in ("size_method", "size_measured", "windows", "fixture"):
        group = next(
            g for g in questions.outstanding(terminal_draft, "s01") if g.id == group_id
        )
        questions.ask(ui, group, terminal_draft, "s01")
    by_terminal = terminal_draft.by_id("s01")

    assert by_canvas.model_dump() == by_terminal.model_dump()
    assert ui.answers == [], "the terminal script should be fully consumed"
