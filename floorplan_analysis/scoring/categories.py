"""Spec section 3: coverage gate, then base 65 plus signed deltas, then clamp.

The gate runs first and is the whole point. A category whose inputs mostly did
not survive extraction returns null with a reason, not a number derived from the
two signals that happened to resolve.
"""

from __future__ import annotations

from .. import config
from ..derive import PlanContext
from ..schemas import CategoryScore, SignalResult
from .signals import CATEGORIES, Signal


def score_category(name: str, signals: list[Signal], ctx: PlanContext) -> CategoryScore:
    results: list[SignalResult] = []
    total_delta = 0.0
    cap: float | None = None
    resolved_count = 0

    for signal in signals:
        outcome = signal.fn(ctx)
        if outcome.resolved:
            resolved_count += 1
            total_delta += outcome.delta
            if outcome.cap is not None:
                cap = outcome.cap if cap is None else min(cap, outcome.cap)
        results.append(
            SignalResult(
                name=signal.name,
                value=outcome.value,
                resolved=outcome.resolved,
                delta=outcome.delta if outcome.resolved else 0.0,
                note=outcome.note,
            )
        )

    coverage = round(resolved_count / len(signals), 3) if signals else 0.0

    if coverage < config.COVERAGE_GATE:
        return CategoryScore(
            category=name,  # type: ignore[arg-type]
            score=None,
            status="insufficient_data",
            coverage=coverage,
            signals=results,
            capped_at=None,
        )

    score = max(config.SCORE_MIN, min(config.SCORE_MAX, config.SCORE_BASE + total_delta))
    applied_cap = None
    if cap is not None and score > cap:
        score = cap
        applied_cap = cap

    return CategoryScore(
        category=name,  # type: ignore[arg-type]
        score=round(score, 1),
        status="scored",
        coverage=coverage,
        signals=results,
        capped_at=applied_cap,
    )


def score_all(ctx: PlanContext) -> list[CategoryScore]:
    return [score_category(name, signals, ctx) for name, signals in CATEGORIES.items()]
