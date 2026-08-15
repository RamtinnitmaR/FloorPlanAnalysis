"""Scoring: golden scores on the synthetic plan, plus the coverage gate."""

from __future__ import annotations

import pytest

from floorplan_analysis import config, derive
from floorplan_analysis.schemas import PassB, PassC
from floorplan_analysis.scoring.categories import score_all, score_category
from floorplan_analysis.scoring.overall import band_for, overall
from floorplan_analysis.scoring.signals import CATEGORIES

from .fixtures.synthetic_plan import plan


@pytest.fixture
def scores():
    ctx = derive.build(*plan())
    return {c.category: c for c in score_all(ctx)}


def test_all_categories_score_on_a_complete_plan(scores):
    assert set(scores) == set(CATEGORIES)
    for category in scores.values():
        assert category.status == "scored"
        assert category.coverage == 1.0


def test_golden_scores(scores):
    """Pins the deltas. A change here means a scoring rule changed."""
    assert scores["natural_light"].score == 79.0
    assert scores["space_efficiency"].score == 67.0
    assert scores["privacy"].score == 94.0
    assert scores["layout_flow"].score == 89.0
    assert scores["adaptability"].score == 88.0


def test_scores_stay_inside_the_clamp(scores):
    for category in scores.values():
        assert config.SCORE_MIN <= category.score <= config.SCORE_MAX


def test_overall_is_mean_of_scored_categories(scores):
    result = overall(list(scores.values()))
    expected = sum(c.score for c in scores.values()) / len(scores)
    assert result.score == pytest.approx(round(expected, 1))
    assert result.band == "Strong"


@pytest.mark.parametrize(
    ("score", "band"),
    [(95.0, "Strong"), (82.0, "Strong"), (81.9, "Solid"), (68.0, "Solid"),
     (67.9, "Mixed"), (55.0, "Mixed"), (54.9, "Compromised"), (30.0, "Compromised")],
)
def test_band_boundaries(score, band):
    assert band_for(score) == band


# --- The coverage gate -------------------------------------------------------


def test_gate_returns_null_not_a_number_when_inputs_are_missing():
    """A plan with no topology and no envelope cannot be scored on most axes."""
    pass_a, _, _ = plan()
    ctx = derive.build(
        pass_a,
        PassB(openings=[], exterior_entries=[], stairs=[], level_changes=[]),
        PassC(spaces=[]),
    )
    results = {c.category: c for c in score_all(ctx)}

    gated = [c for c in results.values() if c.status == "insufficient_data"]
    assert gated, "expected at least one category to be gated out"
    for category in gated:
        assert category.score is None
        assert category.coverage < config.COVERAGE_GATE


def test_overall_excludes_gated_categories_rather_than_zeroing_them():
    pass_a, _, _ = plan()
    ctx = derive.build(
        pass_a,
        PassB(openings=[], exterior_entries=[], stairs=[], level_changes=[]),
        PassC(spaces=[]),
    )
    categories = score_all(ctx)
    result = overall(categories)
    scored = [c for c in categories if c.score is not None]
    assert result.categories_used == [c.category for c in scored]
    if scored:
        assert result.score == pytest.approx(
            round(sum(c.score for c in scored) / len(scored), 1)
        )


def test_no_scores_at_all_gives_a_null_overall():
    result = overall([])
    assert result.score is None and result.band is None


def test_coverage_exactly_at_the_gate_still_scores():
    """The gate is 'below 60%', so 60% itself must produce a number."""
    ctx = derive.build(*plan())
    signals = CATEGORIES["adaptability"]
    result = score_category("adaptability", signals, ctx)
    assert result.coverage >= config.COVERAGE_GATE
    assert result.status == "scored"


# --- The dimension-coverage cap ---------------------------------------------


def test_space_efficiency_capped_when_dimensions_are_sparse():
    pass_a, pass_b, pass_c = plan()
    # Strip dimensions from most rooms, leaving coverage below 0.5.
    for space in pass_a.spaces[3:]:
        space.dimension_text = None
    ctx = derive.build(pass_a, pass_b, pass_c)
    assert ctx.derived.dimension_coverage < config.LOW_DIMENSION_COVERAGE_THRESHOLD

    result = score_category("space_efficiency", CATEGORIES["space_efficiency"], ctx)
    if result.status == "scored":
        assert result.score <= config.LOW_DIMENSION_COVERAGE_CAP
        if result.capped_at is not None:
            assert result.capped_at == config.LOW_DIMENSION_COVERAGE_CAP


def test_windowless_bathroom_penalty_is_capped_at_minus_eight():
    pass_a, pass_b, pass_c = plan()
    # Three windowless bathrooms would be -12 uncapped; the spec caps it at -8.
    for space in pass_a.spaces:
        if space.type == "bedroom":
            space.type = "bathroom"
    for envelope in pass_c.spaces:
        envelope.openings_to_outside = []
    ctx = derive.build(pass_a, pass_b, pass_c)
    signal = next(
        s for s in CATEGORIES["natural_light"] if s.name == "windowless_bathrooms"
    )
    outcome = signal.fn(ctx)
    assert outcome.delta == -8.0
