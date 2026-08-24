"""Narrative generation. The model gets JSON and only JSON.

The image is not passed here, and there is no parameter through which it could
be — that is the enforcement of section 5 rule 1. A model that cannot see the
drawing cannot describe something that is not in the extracted data.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

from .schemas import CategoryScore, Derived, HouseholdFit, OverallScore, PlanInfo
from .validate import ValidationResult, validate

if TYPE_CHECKING:  # pragma: no cover
    # Only ever an annotation here. Importing it for real would pull the whole
    # provider stack — google-genai, httpx — into anything that merely wants to
    # build a payload, and `build_payload` never talks to a model.
    from .extract.client import ExtractionClient

MAX_ATTEMPTS = 2


def build_payload(
    *,
    plan: PlanInfo,
    derived: Derived,
    categories: list[CategoryScore],
    overall: OverallScore,
    household_fit: HouseholdFit | None,
    null_findings: list[str],
    ingest_warnings: list[str],
) -> dict[str, Any]:
    """Exactly what the narrative model is allowed to know."""
    return {
        "plan": plan.model_dump(),
        "derived": derived.model_dump(),
        "scores": {
            "categories": [c.model_dump() for c in categories],
            "overall": overall.model_dump(),
        },
        "household_fit": household_fit.model_dump() if household_fit else None,
        "null_findings": null_findings,
        "ingest_warnings": ingest_warnings,
    }


def _instruction(payload: dict[str, Any], retry_note: str | None) -> str:
    text = (
        "بخش یافته‌ها را از روی این داده‌ی تحلیل بنویس.\n\n"
        f"```json\n{json.dumps(payload, indent=2, sort_keys=True, default=str)}\n```"
    )
    if retry_note:
        text += (
            "\n\nاعتبارسنج نوشته‌ی قبلی‌ات را رد کرد:\n"
            f"{retry_note}\n"
            "هر عددی که می‌نویسی باید در همین داده‌ی بالا باشد. دوباره بنویس و "
            "ارقام بی‌پشتوانه را بردار — به جای گرد کردن به عددی که نزدیک به نظر "
            "می‌رسد، خودِ ادعا را حذف کن."
        )
    return text


def generate(
    client: ExtractionClient,
    payload: dict[str, Any],
    null_findings: list[str] | None = None,
) -> tuple[str, ValidationResult]:
    """Generate, validate, and regenerate once if numbers failed provenance.

    After the retry, offending sentences are dropped rather than shipped. A
    report that is one sentence short beats a report with an invented dimension
    in it.
    """
    # Local, so that importing this module costs nothing: by the time there is
    # a client to call, the provider stack is already loaded anyway.
    from .extract import prompts

    retry_note: str | None = None
    result: ValidationResult | None = None

    for attempt in range(MAX_ATTEMPTS):
        raw = client.call_text(
            name=f"narrative::attempt_{attempt + 1}",
            system=prompts.NARRATIVE,
            content=[{"type": "text", "text": _instruction(payload, retry_note)}],
        )
        result = validate(raw, payload, null_findings)
        if result.ok:
            return result.text, result
        retry_note = "\n".join(
            f"- {item['sentence']} (unsupported: {', '.join(item['numbers'])})"
            for item in result.rejected_sentences
        )

    assert result is not None
    return result.text, result
