"""Phase 1: a draft compiles to the same passes a plan would have been read as.

The reference is `fixtures/synthetic_plan.iranian_plan()`, which is the hand
written extraction of a three-bedroom Iranian apartment. If a draft describing
that same apartment compiles to those same passes, the survey model is not
missing anything the scorer looks at.
"""

from __future__ import annotations

import pytest

from floorplan_analysis import fa
from floorplan_analysis.normalize import parse_dimension
from floorplan_analysis.survey import compile as compile_mod
from floorplan_analysis.survey import measure
from floorplan_analysis.survey.model import (
    SurveyConnection,
    SurveyDraft,
    SurveyEntry,
    SurveySpace,
    WindowGroup,
)
from floorplan_analysis.survey.score import score


def _space(
    id_,
    type_,
    label,
    *,
    w=None,
    length=None,
    area=None,
    walls=(),
    windows=(),
    fixtures=(),
    master=False,
    provenance="measured",
):
    return SurveySpace(
        id=id_,
        type=type_,
        label=label,
        width_m=w,
        length_m=length,
        area_sqm=area,
        provenance=provenance if (w or area) else "unknown",
        exterior_walls=list(walls),
        windows=[WindowGroup(wall=wall, count=n) for wall, n in windows],
        fixtures=list(fixtures),
        is_master=master,
        envelope_checked=True,
    )


@pytest.fixture
def apartment() -> SurveyDraft:
    """The same flat as `iranian_plan()`, as a visitor would have answered it."""
    return SurveyDraft(
        property_type="apartment",
        level="main",
        listing_area_sqm=122.0,
        north_known=True,
        spaces=[
            _space("s01", "bedroom", "اتاق خواب", w=3.80, length=4.20,
                   walls=("south", "west"), windows=(("south", 2),), master=True),
            _space("s02", "bedroom", "اتاق خواب", w=3.20, length=3.50,
                   walls=("south",), windows=(("south", 1),)),
            _space("s03", "bedroom", "اتاق خواب", w=3.00, length=3.40,
                   walls=("west",), windows=(("west", 1),)),
            _space("s04", "bathroom", "حمام", w=2.20, length=1.80),
            _space("s05", "toilet", "سرویس بهداشتی", w=1.50, length=1.10),
            _space("s06", "kitchen", "آشپزخانه", w=3.60, length=3.20,
                   walls=("north",), windows=(("north", 1),), fixtures=("island",)),
            _space("s07", "dining", "ناهارخوری", w=3.00, length=3.00,
                   walls=("north",), windows=(("north", 1),)),
            _space("s08", "reception", "پذیرایی", area=28.0,
                   walls=("south", "east"), windows=(("south", 2), ("east", 1))),
            _space("s09", "living", "هال", w=4.20, length=3.80,
                   walls=("east",), windows=(("east", 1),)),
            _space("s10", "foyer", "ورودی", w=2.00, length=1.60),
            _space("s11", "hall", "راهرو", w=4.50, length=1.20),
            _space("s12", "storage", "انباری", w=1.80, length=1.20),
            _space("s13", "balcony", "بالکن", w=3.00, length=1.60,
                   walls=("south",), windows=(("south", 1),)),
            _space("s14", "closet", "کمد دیواری", w=1.60, length=0.90,
                   fixtures=("wardrobe",)),
        ],
        connections=[
            SurveyConnection(from_id="s10", to_id="s08", kind="cased_opening"),
            SurveyConnection(from_id="s08", to_id="s09", kind="open_boundary"),
            SurveyConnection(from_id="s09", to_id="s07", kind="open_boundary"),
            SurveyConnection(from_id="s07", to_id="s06", kind="cased_opening"),
            SurveyConnection(from_id="s10", to_id="s05", kind="swing_door"),
            SurveyConnection(from_id="s09", to_id="s11", kind="cased_opening"),
            SurveyConnection(from_id="s11", to_id="s01", kind="swing_door"),
            SurveyConnection(from_id="s11", to_id="s02", kind="swing_door"),
            SurveyConnection(from_id="s11", to_id="s03", kind="swing_door"),
            SurveyConnection(from_id="s11", to_id="s04", kind="swing_door"),
            SurveyConnection(from_id="s01", to_id="s14", kind="swing_door"),
            SurveyConnection(from_id="s06", to_id="s12", kind="swing_door"),
            SurveyConnection(from_id="s08", to_id="s13", kind="sliding_door"),
        ],
        entries=[
            SurveyEntry(space_id="s10", role="front"),
            SurveyEntry(space_id="s13", role="outdoor"),
        ],
    )


# --- the dimension round trip ------------------------------------------------


@pytest.mark.parametrize(
    "width,length",
    [(3.8, 4.2), (3.0, 3.0), (1.5, 1.1), (0.9, 1.6), (12.0, 9.8), (2.05, 3.75)],
)
def test_formatted_sides_parse_back(width, length):
    """Whatever `measure` prints, `normalize` must read back unchanged.

    This is the seam between the two halves of the product, and it is exactly
    the kind of thing that works until someone changes a rounding rule.
    """
    dimension = parse_dimension(measure.format_sides(width, length))
    assert dimension.source == "printed"
    assert dimension.width_mm == round(width * 1000)
    assert dimension.length_mm == round(length * 1000)


@pytest.mark.parametrize("area", [28.0, 18.5, 122.0, 6.0])
def test_formatted_area_parses_back(area):
    dimension = parse_dimension(measure.format_area(area))
    assert dimension.source == "printed"
    assert dimension.area_sqm == area


def test_bare_integer_sides_still_carry_a_unit():
    """«۳ در ۴» is rejected by the parser, so the formatter must not emit it."""
    assert measure.format_sides(3, 4) == "۳٫۰۰ در ۴٫۰۰"
    assert parse_dimension("۳ در ۴").source == "absent"
    assert parse_dimension(measure.format_sides(3, 4)).source == "printed"


# --- compilation -------------------------------------------------------------


def test_every_space_survives_compilation(apartment):
    pass_a, _, _ = compile_mod.compile_all(apartment)
    assert [s.id for s in pass_a.spaces] == [s.id for s in apartment.spaces]
    assert all(s.dimension_text for s in pass_a.spaces)
    assert pass_a.plan.north_arrow_present is True
    assert pass_a.plan.stated_total_area.value_sqm == 122.0


def test_master_flag_becomes_a_label_hint(apartment):
    """The flag is useless unless it reaches the label `derive` searches."""
    pass_a, _, _ = compile_mod.compile_all(apartment)
    master = next(s for s in pass_a.spaces if s.id == "s01")
    assert any(hint in master.label_verbatim for hint in fa.MASTER_LABEL_HINTS)


def test_unchecked_envelope_is_omitted_not_emptied(apartment):
    """A room nobody looked at is unknown, not windowless."""
    apartment.by_id("s03").envelope_checked = False
    _, _, pass_c = compile_mod.compile_all(apartment)
    assert "s03" not in {e.id for e in pass_c.spaces}
    assert "s04" in {e.id for e in pass_c.spaces}  # checked, genuinely no windows


def test_dangling_connections_are_dropped(apartment):
    apartment.connections.append(
        SurveyConnection(from_id="s01", to_id="s99", kind="swing_door")
    )
    _, pass_b, _ = compile_mod.compile_all(apartment)
    assert all(o.to != "s99" for o in pass_b.openings)


# --- scoring end to end, with no credentials ---------------------------------


def test_draft_scores_without_a_model_call(apartment):
    report = score(apartment)

    insufficient = [c.category for c in report.categories if c.score is None]
    assert not insufficient, f"dropped categories: {insufficient}"

    assert report.overall.score is not None
    assert report.narrative is None  # no client passed, so no narrative
    assert report.meta.passes == []


def test_survey_scores_identically_to_the_hand_written_extraction(apartment):
    """The invariant the whole design rests on.

    `iranian_plan()` is the same flat, written as an extraction rather than as a
    survey. If the two disagree on any category, the draft model has lost
    something the scorer reads — which is the only way this approach can fail
    quietly.
    """
    from .fixtures.synthetic_plan import iranian_plan

    from floorplan_analysis import derive
    from floorplan_analysis.scoring.categories import score_all
    from floorplan_analysis.scoring.overall import overall as compute_overall

    reference = score_all(derive.build(*iranian_plan()))
    surveyed = score(apartment).categories

    assert {c.category: c.score for c in surveyed} == {
        c.category: c.score for c in reference
    }
    assert score(apartment).overall.score == compute_overall(reference).score


def test_dropping_the_master_kills_the_privacy_category(apartment):
    """The single highest-leverage answer in the whole wizard."""
    for space in apartment.spaces:
        space.is_master = False
        if space.type == "bedroom":
            # Areas would otherwise let `_pick_master` fall back to the largest.
            space.width_m = space.length_m = None
            space.area_sqm = None

    privacy = next(
        c for c in score(apartment).categories if c.category == "privacy"
    )
    assert privacy.status == "insufficient_data"
    assert privacy.score is None


def test_soft_provenance_reaches_the_reader(apartment):
    apartment.by_id("s08").provenance = "apportioned"
    apartment.by_id("s02").provenance = "paced"

    findings = " ".join(score(apartment).null_findings)
    assert "متراژ آگهی" in findings
    assert "قدم شمردن" in findings


def test_measured_rooms_produce_no_caveat(apartment):
    assert compile_mod.provenance_caveats(apartment) == []
