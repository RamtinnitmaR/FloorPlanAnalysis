"""Phase 4: shaping, the dissection, and the drawn sheet.

The rendering dependencies are optional, so most of this file skips without
them. The geometry tests do not need them and always run — the dissection is
where the interesting failures live, and it is pure arithmetic.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from floorplan_analysis.ingest import ingest
from floorplan_analysis.survey import layout as layout_mod
from floorplan_analysis.survey import render_spec
from floorplan_analysis.survey.model import SurveyDraft

SAMPLE = Path(__file__).resolve().parents[1] / "samples" / "survey-example.json"


@pytest.fixture
def draft() -> SurveyDraft:
    return SurveyDraft.model_validate(json.loads(SAMPLE.read_text()))


@pytest.fixture
def plan(draft) -> layout_mod.Layout:
    return layout_mod.build(draft)


# --- the dissection ----------------------------------------------------------


def test_every_space_gets_a_rectangle(draft, plan):
    assert set(plan.rooms) == {s.id for s in draft.spaces}


def test_rooms_never_overlap(plan):
    ids = list(plan.rooms)
    for i, a_id in enumerate(ids):
        for b_id in ids[i + 1 :]:
            a, b = plan.rooms[a_id], plan.rooms[b_id]
            across = min(a.x1, b.x1) - max(a.x0, b.x0)
            down = min(a.y1, b.y1) - max(a.y0, b.y0)
            assert not (across > 1e-6 and down > 1e-6), f"{a_id} overlaps {b_id}"


def test_rooms_exactly_fill_the_envelope(plan):
    total = sum(r.area for r in plan.rooms.values())
    assert total == pytest.approx(plan.envelope.area, rel=1e-6)


def test_room_areas_track_the_surveyed_areas(draft, plan):
    """Close to the real area, but not exactly — the repair pass trades rectangles.

    `_repair` swaps rectangles between rooms of similar size when it buys a door
    that could otherwise not be drawn, so a room can end up in a rectangle up to
    `SWAP_AREA_TOLERANCE` off its own area. That is the intended trade: a room
    drawn a quarter too large is a far smaller lie than a missing door.
    """
    for space in draft.spaces:
        if space.area_sqm is None and space.width_m is None:
            continue
        surveyed = layout_mod._area_of(space)
        drawn = plan.rooms[space.id].area
        error = abs(drawn - surveyed) / max(drawn, surveyed)
        assert error <= layout_mod.SWAP_AREA_TOLERANCE + 1e-6, (
            f"{space.id}: drawn {drawn:.1f} vs surveyed {surveyed:.1f}"
        )


def test_no_room_is_an_unreadable_sliver(plan):
    """A 60:1 rectangle reads as a corridor whatever its label says."""
    worst = max(r.aspect for r in plan.rooms.values())
    assert worst < 5.0, f"worst aspect ratio {worst:.1f}"


def test_most_of_the_graph_is_drawable(plan):
    """A floor is a floor: not every adjacency survives a rectangular schematic.

    The floor here is deliberately below what the sample actually achieves, so
    this catches a regression in the dissection rather than pinning a number
    that any retuning would have to chase.
    """
    assert plan.realization_rate >= 0.70


def test_unrealized_adjacencies_are_reported_not_invented(draft, plan):
    drawn = {(a.a, a.b) for a in plan.realized}
    for pair in plan.unrealized:
        assert pair not in drawn
    assert len(plan.realized) + len(plan.unrealized) == len(draft.connections)


def test_layout_is_deterministic(draft):
    assert layout_mod.build(draft).rooms == layout_mod.build(draft).rooms


def test_an_empty_draft_does_not_crash():
    empty = layout_mod.build(SurveyDraft())
    assert empty.rooms == {}


def test_unmeasured_rooms_still_get_a_rectangle():
    """The dissection needs an area for every room, measured or not."""
    partial = SurveyDraft.model_validate(json.loads(SAMPLE.read_text()))
    for space in partial.spaces:
        space.width_m = space.length_m = space.area_sqm = None
    built = layout_mod.build(partial)
    assert len(built.rooms) == len(partial.spaces)
    assert all(r.area > 0 for r in built.rooms.values())


# --- shaping -----------------------------------------------------------------

reshaper = pytest.importorskip("arabic_reshaper")
pytest.importorskip("bidi")

from floorplan_analysis.survey import render, text  # noqa: E402


def test_shaping_joins_the_letters():
    """Connected forms are narrower than isolated ones, which is the whole point."""
    raw = "اتاق خواب مستر"
    assert text.text_size(text.shape(raw), 40)[0] < text.text_size(raw, 40)[0]


def test_shaping_reverses_the_visual_order():
    shaped = text.shape("پذیرایی")
    # First logical letter ends up last visually in a right-to-left run.
    assert shaped != "پذیرایی"
    assert len(shaped) == len("پذیرایی")


def test_lam_alef_becomes_one_ligature():
    """Mandatory in Arabic script: without it «لا» renders as a misspelling."""
    shaped = text.shape("لازم")
    assert len(shaped) < len("لازم")


def test_digits_inside_a_persian_string_keep_their_order():
    shaped = text.shape("۳٫۵۰ در ۴٫۲۰")
    assert "۳٫۵۰" in shaped and "۴٫۲۰" in shaped


def test_the_chosen_font_can_draw_persian():
    font = text.load_font(30)
    for ch in "پچژگکی۰۹٫":
        assert font.getmask(ch).getbbox(), ch


# --- the sheet ---------------------------------------------------------------


def test_sheet_passes_the_ingest_gate(draft, tmp_path):
    """The gate `fpa analyze` runs. A sheet that trips it is useless."""
    out = tmp_path / "plan.png"
    render.save(draft, str(out))

    ingested = ingest(out)
    assert [f.code for f in ingested.findings] == []
    assert ingested.meta.long_edge_px == render_spec.SHEET_LONG_EDGE_PX
    # Resizing on the way in would mean the type we sized so carefully is not
    # the type the vision pass actually sees.
    assert ingested.meta.working_width == ingested.meta.original_width


def test_sheet_is_mostly_white_with_real_ink(draft):
    """Catches both a blank sheet and one that has been drawn over entirely."""
    image = render.render(draft).convert("L")
    histogram = image.histogram()
    dark = sum(histogram[:128])
    fraction = dark / (image.width * image.height)
    assert 0.005 < fraction < 0.25, fraction


def test_open_boundary_leaves_no_wall(draft):
    """The kitchen-open-to-living case, which Pass B has to read as one space."""
    plan = layout_mod.build(draft)
    open_edges = [a for a in plan.realized if a.kind == "open_boundary"]
    assert open_edges, "the sample has open boundaries; the layout dropped them all"


def test_render_is_deterministic(draft):
    assert render.render(draft).tobytes() == render.render(draft).tobytes()


def test_labels_do_not_collide(draft):
    """Two room names drawn on top of each other is text the model reads as neither."""
    plan = layout_mod.build(draft)
    placed: list[tuple[int, int, int, int]] = []
    sheet = render._sheet_for(plan.envelope)

    for space in sorted(
        draft.spaces, key=lambda s: plan.rooms[s.id].area, reverse=True
    ):
        rect = plan.rooms[space.id]
        tile = render._text_block(
            "x" * 4, None, int(sheet.length(rect.width) * 0.92)
        )
        cx, cy = sheet.px(*rect.centre)
        pos = render._free_position(
            (int(cx - tile.width / 2), int(cy - tile.height / 2)), tile.size, placed
        )
        box = (pos[0], pos[1], pos[0] + tile.width, pos[1] + tile.height)
        assert not any(render._overlaps(box, other) for other in placed)
        placed.append(box)


def test_no_room_names_are_printed_outside_the_plan(draft):
    """Text in the margin competes with the labels inside it.

    A captioned north arrow and a margin note listing which doors were dropped
    both got read back as rooms by a real extraction pass — three phantom spaces
    on a fourteen-room sheet, including a second پذیرایی and a second آشپزخانه.
    Nothing drawn outside the envelope may name a room.
    """
    from floorplan_analysis import fa

    plan = layout_mod.build(draft)
    assert plan.unrealized, "the sample is meant to exercise the dropped-door note"

    class Spy:
        """Collects the strings the sheet furniture asks to draw."""

        def __init__(self):
            self.texts: list[str] = []

        def text(self, xy, string, **kwargs):
            self.texts.append(string)

        def __getattr__(self, name):
            return lambda *a, **k: None

    spy = Spy()
    render._draw_sheet_notes(spy, draft, plan)
    render._draw_north_arrow(spy)
    drawn = " ".join(spy.texts)

    assert drawn, "nothing was drawn, so this test proves nothing"
    for space in draft.spaces:
        name = fa.space_name(space.label, space.type)
        assert text.shape(name) not in drawn, f"{name} is named outside the plan"


def test_windows_that_cannot_be_placed_are_reported_not_dropped(draft, plan):
    """A window with nowhere to go used to vanish without a word.

    Unrealised doors were already reported; windows were not, so a sheet could
    silently lose four of eleven openings and read as a flat with little
    daylight. `daylit_ratio` and `south_facing_ratio` are both per habitable
    room, so this moves the score directly.
    """
    assert plan.windows_total == sum(
        w.count for s in draft.spaces for w in s.windows
    )
    assert plan.windows_placed <= plan.windows_total

    undrawn = plan.undrawn_windows(draft)
    assert len(undrawn) == 0 or plan.windows_placed < plan.windows_total
    assert sum(count for _, _, count in undrawn) == (
        plan.windows_total - plan.windows_placed
    )


def test_the_layout_places_most_windows_on_the_envelope(plan):
    """Weighted into the objective from measurement, not taste.

    Not all of them: `layout.DISTORTION_WEIGHT` deliberately gives up some
    window placement to keep rooms in something like their real proportions, so
    this floor is well below what a fidelity-first setting would reach.
    """
    assert plan.window_rate >= 0.60


# --- manual layout correction ------------------------------------------------


def test_a_hint_pins_the_room_to_that_wall(draft):
    from floorplan_analysis.survey.model import LayoutHint

    unpinned = layout_mod.build(draft)
    assert not unpinned.on_envelope("s06", "north"), "already there; pick another room"

    draft.layout_hints = [LayoutHint(space_id="s06", wall="north")]
    pinned = layout_mod.build(draft)

    assert pinned.on_envelope("s06", "north")
    assert (pinned.hints_met, pinned.hints_total) == (1, 1)


def test_hints_never_change_the_score(draft):
    """The whole safety property of `fpa survey adjust`.

    A hint moves rectangles on a drawing. If one could move a category score,
    the tool would be a way to talk the analyser into a better answer, which is
    the opposite of what it is for.
    """
    from floorplan_analysis.survey.model import LayoutHint
    from floorplan_analysis.survey.score import score

    before = score(draft)
    draft.layout_hints = [
        LayoutHint(space_id="s06", wall="north"),
        LayoutHint(space_id="s08", wall="south"),
    ]
    after = score(draft)

    assert {c.category: c.score for c in before.categories} == {
        c.category: c.score for c in after.categories
    }
    assert before.overall.score == after.overall.score


def test_an_impossible_hint_degrades_rather_than_crashes(draft):
    """Two rooms cannot both hold the same corner; the drawing still has to come out."""
    from floorplan_analysis.survey.model import LayoutHint

    draft.layout_hints = [
        LayoutHint(space_id=s.id, wall="north") for s in draft.spaces
    ]
    plan = layout_mod.build(draft)

    assert len(plan.rooms) == len(draft.spaces)
    assert plan.hints_met < plan.hints_total
    assert sum(r.area for r in plan.rooms.values()) == pytest.approx(
        plan.envelope.area, rel=1e-6
    )


def test_hints_are_not_read_by_the_compiler(draft):
    """`compile` is the boundary the hints must not cross."""
    from floorplan_analysis.survey import compile as compile_mod
    from floorplan_analysis.survey.model import LayoutHint

    plain = compile_mod.compile_all(draft)
    draft.layout_hints = [LayoutHint(space_id="s01", wall="east")]
    hinted = compile_mod.compile_all(draft)

    assert [p.model_dump() for p in plain] == [p.model_dump() for p in hinted]


# --- a building that is not a box --------------------------------------------


def test_a_notch_leaves_the_floor_area_alone(draft):
    """The site rectangle grows; what the visitor surveyed does not."""
    from floorplan_analysis.survey.model import LayoutNotch

    plain = layout_mod.build(draft)
    draft.layout_notches = [LayoutNotch(corner="northwest", size="medium")]
    draft.layout_order = []
    notched = layout_mod.build(draft)

    floor = sum(r.area for r in plain.rooms.values())
    assert sum(r.area for r in notched.rooms.values()) == pytest.approx(floor, rel=1e-6)
    assert notched.envelope.area > plain.envelope.area


def test_a_notched_sheet_still_passes_the_ingest_gate(draft, tmp_path):
    """An L-shaped plan is still a plan the analyzer will read."""
    from floorplan_analysis.survey.model import LayoutNotch

    draft.layout_notches = [LayoutNotch(corner="southeast", size="medium")]
    draft.layout_order = []
    path = tmp_path / "notched.png"
    render.save(draft, str(path))

    result = ingest(str(path))
    assert not [f for f in result.findings if f.severity == "blocker"]


def test_the_sheet_does_not_draw_a_wall_the_building_does_not_have(draft):
    """The outer line follows the exterior runs, not the bounding box.

    Drawing a rectangle round an L would tell Pass C the building reaches into
    the corner it does not, which is exactly the kind of thing the sheet exists
    not to do.
    """
    from floorplan_analysis.survey.model import LayoutNotch

    draft.layout_notches = [LayoutNotch(corner="northeast", size="large")]
    draft.layout_order = []
    plan = layout_mod.build(draft)
    void = next(iter(plan.voids.values()))

    image = render.render(draft, plan)
    sheet = render._sheet_for(plan.envelope)
    # A point just inside the missing corner, on what would be the top edge.
    x, y = sheet.px((void.x0 + void.x1) / 2, plan.envelope.y0)
    patch = image.crop((int(x) - 4, int(y) - 4, int(x) + 4, int(y) + 4))
    assert min(patch.convert("L").getextrema()) > 200, "ink where the wall isn't"


def test_drawing_corrections_are_not_read_by_the_compiler(draft):
    """`compile` is the boundary the notch and the swing must not cross either."""
    from floorplan_analysis.survey import compile as compile_mod
    from floorplan_analysis.survey.model import LayoutNotch

    plain = compile_mod.compile_all(draft)
    draft.layout_notches = [LayoutNotch(corner="southwest", size="large")]
    draft.layout_shape_asked = True
    draft.connections[0].swing_into = draft.connections[0].to_id
    corrected = compile_mod.compile_all(draft)

    assert [p.model_dump() for p in plain] == [p.model_dump() for p in corrected]


# --- stability, for the live canvas ------------------------------------------


def _relative(rect, envelope):
    cx, cy = rect.centre
    return (cx - envelope.x0) / envelope.width, (cy - envelope.y0) / envelope.height


def _drifts(before, after):
    out = []
    for space_id in after.rooms:
        if space_id in before.rooms:
            ax, ay = _relative(before.rooms[space_id], before.envelope)
            bx, by = _relative(after.rooms[space_id], after.envelope)
            out.append((((ax - bx) ** 2 + (ay - by) ** 2) ** 0.5) / (2**0.5))
    return out


def _grow_room_by_room(stable: bool):
    """Add rooms one at a time, the way the canvas does, and watch the others."""
    from floorplan_analysis.survey.model import SurveyConnection, SurveySpace

    types = [
        "foyer", "reception", "living", "kitchen", "dining", "bedroom",
        "bedroom", "bathroom", "hall", "bedroom", "toilet", "balcony",
    ]
    draft = SurveyDraft()
    previous = None
    drifts: list[float] = []
    for n, space_type in enumerate(types, start=1):
        draft.spaces.append(
            SurveySpace(
                id=f"s{n:02d}", type=space_type, width_m=3.0, length_m=3.5,
                provenance="measured", envelope_checked=True,
            )
        )
        if n > 1:
            draft.connections.append(
                SurveyConnection(
                    from_id=f"s{n - 1:02d}", to_id=f"s{n:02d}", kind="swing_door"
                )
            )
        current = layout_mod.build(draft, previous if stable else None)
        if previous is not None:
            drifts += _drifts(previous, current)
        if stable:
            draft.layout_order = current.order
        previous = current
    return drifts


def test_the_layout_holds_still_as_rooms_are_added():
    """The premise of a clickable map: the room you tapped is where you left it.

    Re-solving the dissection from scratch after every new room moved more than
    half the rooms noticeably each time, which makes tapping meaningless. The
    stability term is what makes the canvas usable, so it is worth pinning.
    """
    unstable = _grow_room_by_room(stable=False)
    stable = _grow_room_by_room(stable=True)

    def disruptive(drifts):
        return sum(1 for d in drifts if d > 0.2) / len(drifts)

    assert sum(stable) / len(stable) < 0.15
    assert disruptive(stable) < 0.25
    # And it is doing real work, not passing by luck.
    assert disruptive(stable) < disruptive(unstable) / 2


def test_a_remembered_order_survives_a_reload(draft):
    """Reopening a draft must not rearrange the flat."""
    first = layout_mod.build(draft)
    draft.layout_order = first.order

    reopened = SurveyDraft.model_validate(draft.model_dump())
    second = layout_mod.build(reopened)

    assert max(_drifts(first, second)) < 0.05


def test_the_remembered_order_tolerates_a_removed_room(draft):
    draft.layout_order = layout_mod.build(draft).order
    draft.layout_order.insert(0, "s99-gone")
    draft.spaces.pop()

    plan = layout_mod.build(draft)
    assert set(plan.rooms) == {s.id for s in draft.spaces}
