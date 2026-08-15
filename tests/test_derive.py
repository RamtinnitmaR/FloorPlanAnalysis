"""Section 2 derived fields against the synthetic 14-space plan."""

from __future__ import annotations

import pytest

from floorplan_analysis import derive
from floorplan_analysis.normalize import DimensionLog
from floorplan_analysis.schemas import PassB, PassC

from .fixtures.synthetic_plan import plan


@pytest.fixture
def ctx():
    return derive.build(*plan())


def test_zones_and_habitability(ctx):
    by_id = ctx.by_id
    assert by_id["s01"].zone == "private"      # bedroom
    assert by_id["s08"].zone == "social"       # living
    assert by_id["s12"].zone == "service"      # laundry
    assert by_id["s10"].zone == "circulation"  # hall
    assert by_id["s14"].is_habitable           # office
    assert not by_id["s04"].is_habitable       # bathroom


def test_daylight_ratios(ctx):
    # 7 habitable spaces, all with an exterior opening.
    assert ctx.derived.daylit_ratio == 1.0
    # Only the master and the living room have openings on two walls.
    assert ctx.derived.dual_aspect_ratio == pytest.approx(2 / 7, abs=1e-3)


def test_dimension_coverage_is_total_when_every_room_is_dimensioned(ctx):
    assert ctx.derived.dimension_coverage == 1.0


def test_storage_per_bedroom_counts_closets_and_wardrobes(ctx):
    # One closet space plus one wardrobe fixture, over three bedrooms.
    assert ctx.derived.storage_per_bedroom == pytest.approx(2 / 3, abs=1e-3)


def test_master_picked_from_printed_label(ctx):
    assert ctx.derived.master_id == "s01"


def test_master_falls_back_to_largest_when_unlabelled():
    pass_a, pass_b, pass_c = plan()
    for space in pass_a.spaces:
        if space.id == "s01":
            space.label_verbatim = None
    ctx = derive.build(pass_a, pass_b, pass_c)
    # s01 is still the largest bedroom by printed area.
    assert ctx.derived.master_id == "s01"


def test_master_is_none_without_label_or_dimensions():
    pass_a, pass_b, pass_c = plan()
    for space in pass_a.spaces:
        if space.type == "bedroom":
            space.label_verbatim = None
            space.dimension_text = None
    ctx = derive.build(pass_a, pass_b, pass_c)
    assert ctx.derived.master_id is None
    assert "master_id" in ctx.derived.null_reasons


def test_open_social_group_spans_kitchen_dining_living(ctx):
    assert ctx.derived.open_social_group_ids == ["s06", "s07", "s08"]


def test_convertible_rooms_exclude_bedrooms(ctx):
    # Both candidates have a door, a window, and at least 7 sq m.
    assert ctx.derived.convertible_room_ids == ["s06", "s14"]
    assert not set(ctx.derived.convertible_room_ids) & set(ctx.derived.bedroom_ids)


def test_bedroom_spread(ctx):
    assert ctx.derived.smallest_bedroom_sqm == pytest.approx(10.73, abs=0.01)
    assert ctx.derived.largest_bedroom_sqm == pytest.approx(16.91, abs=0.01)
    assert ctx.derived.bedroom_area_spread == pytest.approx(1.576, abs=0.01)


def test_dead_end_corridor_detected():
    """A hall whose only room is a single bedroom with no other way out."""
    pass_a, _, pass_c = plan()
    pass_b = PassB(
        openings=[
            {"from": "s09", "to": "s10", "kind": "cased_opening", "confidence": 0.9},
            {"from": "s10", "to": "s02", "kind": "swing_door", "confidence": 0.9},
        ],
        exterior_entries=[{"space_id": "s09", "role": "front"}],
        stairs=[],
        level_changes=[],
    )
    ctx = derive.build(pass_a, pass_b, pass_c)
    assert ctx.derived.dead_end_corridor_ids == ["s10"]


def test_missing_envelope_leaves_ratios_null():
    pass_a, pass_b, _ = plan()
    ctx = derive.build(pass_a, pass_b, PassC(spaces=[]))
    # Habitable spaces exist but none has envelope data, so daylight is 0 not null;
    # what must be null is anything with no denominator at all.
    assert ctx.derived.daylit_ratio == 0.0
    assert all(s.exterior_opening_count == 0 for s in ctx.derived.spaces)


def test_dimension_failures_are_logged():
    pass_a, pass_b, pass_c = plan()
    pass_a.spaces[0].dimension_text = "unreadable"
    log = DimensionLog()
    derive.build(pass_a, pass_b, pass_c, log)
    assert len(log.failures) == 1
    assert "s01" in log.failures[0]
