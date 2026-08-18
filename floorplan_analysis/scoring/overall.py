"""Overall livability: the unweighted mean of the categories that actually scored.

Gated-out categories are excluded from the mean, not counted as zero. Treating
"we could not tell" as "bad" is exactly the invention the coverage gate exists
to prevent.
"""

from __future__ import annotations

from .. import config
from ..schemas import CategoryScore, OverallScore


def band_for(score: float) -> str:
    for threshold, label in config.BANDS:
        if score >= threshold:
            return label
    return config.BANDS[-1][1]


def overall(categories: list[CategoryScore]) -> OverallScore:
    scored = [c for c in categories if c.score is not None]
    if not scored:
        return OverallScore(score=None, band=None, categories_used=[])
    mean = sum(c.score or 0.0 for c in scored) / len(scored)
    return OverallScore(
        score=round(mean, 1),
        band=band_for(mean),
        categories_used=[c.category for c in scored],
    )
