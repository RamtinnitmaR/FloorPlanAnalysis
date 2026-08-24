"""Scoring a survey draft. No image, no model call, no credentials.

This is the payoff of the whole design: because nothing in derivation or scoring
reads geometry, a draft can go straight through `pipeline.score_passes` and come
out as the same `Report` an analysed photograph produces.

The one addition is the provenance caveats. Scoring cannot tell a paced room
from a laser-measured one — nor should it, since the thresholds are the same
either way — so the difference is appended to the report's null findings, where
the reader and the narrative model both see it.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from ..pipeline import score_passes
from ..schemas import Profile, Report
from . import compile as compile_mod
from .model import SurveyDraft

if TYPE_CHECKING:  # pragma: no cover
    # An annotation only. Scoring a draft is arithmetic — no image, no model, no
    # credentials — and this module stays importable without a provider stack so
    # that a host application can score without depending on one.
    from ..extract.client import ExtractionClient


def score(
    draft: SurveyDraft,
    *,
    profile: Profile | None = None,
    client: ExtractionClient | None = None,
    on_progress=None,
) -> Report:
    """Full report for a draft. Pass a client only to add the Persian narrative."""
    pass_a, pass_b, pass_c = compile_mod.compile_all(draft)

    report = score_passes(
        pass_a,
        pass_b,
        pass_c,
        image=compile_mod.synthetic_image_meta(draft),
        profile=profile,
        client=client,
        on_progress=on_progress,
    )

    caveats = compile_mod.provenance_caveats(draft)
    if not caveats:
        return report
    # Prepended rather than appended: how the numbers were obtained frames every
    # finding that follows from them.
    return report.model_copy(
        update={"null_findings": caveats + list(report.null_findings)}
    )
