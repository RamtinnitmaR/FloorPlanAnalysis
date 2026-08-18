"""Household fit: weights, sub-scores, priority ordering, and the +/-15 clamp."""

from __future__ import annotations

import pytest

from floorplan_analysis import config, derive
from floorplan_analysis.schemas import CategoryScore, Child, Profile
from floorplan_analysis.scoring.categories import score_all
from floorplan_analysis.scoring.household import evaluate, weights_for
from floorplan_analysis.scoring.overall import overall

from .fixtures.synthetic_plan import plan


@pytest.fixture
def ctx():
    return derive.build(*plan())


def test_default_profile_has_flat_weights():
    assert set(weights_for(Profile()).values()) == {1.0}


def test_flags_multiply_together():
    profile = Profile(children=[Child(age_band="0-8")], works_from_home="always")
    weights = weights_for(profile)
    # natural light: 0.8 (children) x 1.3 (WFH always)
    assert weights["natural_light"] == pytest.approx(1.04)
    # layout flow: 1.3 x 0.9
    assert weights["layout_flow"] == pytest.approx(1.17)


def test_step_free_weights_favour_layout_flow():
    weights = weights_for(Profile(step_free_required=True))
    assert weights["layout_flow"] == pytest.approx(1.5)
    assert weights["privacy"] == pytest.approx(0.8)


# --- Sub-score gating --------------------------------------------------------


def test_sub_scores_appear_only_when_their_flag_is_on(ctx):
    categories = score_all(ctx)
    general = overall(categories).score

    plain = evaluate(ctx, categories, Profile(), general)
    assert plain.sub_scores == []

    flagged = evaluate(
        ctx,
        categories,
        Profile(
            children=[Child(age_band="0-8")],
            works_from_home="always",
            cooking="daily",
            hosts_overnight="often",
            hosts_guests="often",
            step_free_required=True,
        ),
        general,
    )
    names = {s.name for s in flagged.sub_scores}
    assert names == {
        "child_safety", "work_from_home", "kitchen_and_daily_meals",
        "guest_capacity", "guest_hosting", "step_free_access",
    }


def test_sub_scores_span_the_full_range(ctx):
    """A rule set with nothing wrong reaches 100, so its gap does not outrank
    a real fault elsewhere in the priority list."""
    categories = score_all(ctx)
    fit = evaluate(ctx, categories, Profile(works_from_home="always"), overall(categories).score)
    wfh = next(s for s in fit.sub_scores if s.name == "work_from_home")
    assert wfh.score == 100.0
    assert wfh.concerns == []


def test_step_free_always_carries_the_clearance_caveat(ctx):
    categories = score_all(ctx)
    fit = evaluate(ctx, categories, Profile(aging_in_place=True), overall(categories).score)
    step_free = next(s for s in fit.sub_scores if s.name == "step_free_access")
    assert any("شعاع گردش" in c for c in step_free.caveats)


def test_stairs_drive_step_free_down(ctx):
    pass_a, pass_b, pass_c = plan()
    pass_b.stairs = [
        {"id": "st1", "adjacent_space_id": "s09", "direction": "up", "enclosed": None}
    ]
    stairs_ctx = derive.build(pass_a, pass_b, pass_c)
    categories = score_all(stairs_ctx)
    fit = evaluate(
        stairs_ctx, categories, Profile(step_free_required=True), overall(categories).score
    )
    step_free = next(s for s in fit.sub_scores if s.name == "step_free_access")
    assert step_free.score < 50
    assert step_free.concerns


# --- Priorities --------------------------------------------------------------


def test_priorities_report_concerns_not_good_news(ctx):
    categories = score_all(ctx)
    profile = Profile(
        children=[Child(age_band="0-8")], works_from_home="always",
        cooking="daily", hosts_overnight="often",
    )
    fit = evaluate(ctx, categories, profile, overall(categories).score)
    assert len(fit.priorities) <= 3
    assert [p.rank for p in fit.priorities] == list(range(1, len(fit.priorities) + 1))
    # Priorities must be ordered by descending weighted gap.
    assert fit.priorities == sorted(fit.priorities, key=lambda p: -p.priority)
    # A sub-score with no concerns must not supply priority text.
    clean = {s.name for s in fit.sub_scores if not s.concerns}
    for item in fit.priorities:
        if item.source in clean:
            assert "بدون ایراد مشخص" in item.text


# --- The +/-15 reconciliation ------------------------------------------------


def _fixed(category: str, score: float) -> CategoryScore:
    return CategoryScore(
        category=category, score=score, status="scored", coverage=1.0,
        signals=[], capped_at=None,
    )


def test_fit_is_clamped_and_flagged_when_it_diverges_too_far(ctx):
    """The fit score reuses the same category scores, so a wide divergence means
    the two computations disagree. It must be clamped and reported, not shipped.

    The divergence is forced here by handing in a general score that does not
    match the categories — which is exactly the upstream inconsistency the guard
    exists to catch.
    """
    categories = [_fixed(name, 40.0) for name in (
        "natural_light", "space_efficiency", "privacy", "layout_flow", "adaptability"
    )]
    inconsistent_general = 90.0

    fit = evaluate(ctx, categories, Profile(step_free_required=True), inconsistent_general)

    assert fit.rule_conflict is not None
    assert "تعارض قاعده" in fit.rule_conflict
    assert abs(fit.score - inconsistent_general) <= config.MAX_FIT_DIVERGENCE + 1e-6


def test_spec_weight_table_cannot_trip_the_divergence_guard(ctx):
    """A regression guard on the weight table itself.

    With the spec's weights and the 30-95 category clamp, the worst achievable
    divergence is about 11.6 points — inside the 15-point tolerance. If someone
    makes the weights more extreme, this test fails and tells them the fit score
    can now contradict the general score.
    """
    from itertools import combinations, product

    from floorplan_analysis.scoring.household import CATEGORY_ORDER

    profiles = [
        Profile(children=kids, works_from_home=wfh, hosts_overnight=hosts,
                hosts_guests=guests, step_free_required=step_free)
        for kids, wfh, hosts, guests, step_free in product(
            [[], [Child(age_band="0-8")]], ["never", "always"],
            ["never", "often"], ["rarely", "often"], [False, True],
        )
    ]

    worst = 0.0
    for profile in profiles:
        weights = weights_for(profile)
        total = sum(weights.values())
        for count in range(6):
            for high in combinations(CATEGORY_ORDER, count):
                scores = {
                    c: (config.SCORE_MAX if c in high else config.SCORE_MIN)
                    for c in CATEGORY_ORDER
                }
                general = sum(scores.values()) / len(scores)
                fit = sum(scores[c] * weights[c] for c in CATEGORY_ORDER) / total
                worst = max(worst, abs(fit - general))

    assert worst < config.MAX_FIT_DIVERGENCE, (
        f"weight table now permits a {worst:.1f}-point divergence, which exceeds "
        f"the {config.MAX_FIT_DIVERGENCE}-point tolerance"
    )


def test_no_conflict_flagged_for_a_normal_plan(ctx):
    categories = score_all(ctx)
    general = overall(categories).score
    fit = evaluate(ctx, categories, Profile(cooking="daily"), general)
    assert fit.rule_conflict is None
    assert abs(fit.score - general) <= config.MAX_FIT_DIVERGENCE


def test_fit_is_null_when_every_category_was_gated_out(ctx):
    gated = [
        CategoryScore(
            category=name, score=None, status="insufficient_data",
            coverage=0.0, signals=[], capped_at=None,
        )
        for name in ("natural_light", "space_efficiency", "privacy", "layout_flow", "adaptability")
    ]
    fit = evaluate(ctx, gated, Profile(), None)
    assert fit.score is None and fit.band is None
