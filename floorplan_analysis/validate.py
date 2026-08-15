"""Post-generation validation of the narrative. Spec section 5.

The load-bearing check is numeric provenance: reject any sentence containing a
number that does not appear in the JSON payload. That one check catches most
hallucinated dimensions, which are the failure mode that would most damage
trust in this report.

Building the allowed set is where the care goes. A naive "collect every number
in the JSON" set produces false positives on sentences the model was right to
write — "three bedrooms" as "3 bedrooms" is a count the payload implies but does
not literally contain. So the allowed set also carries list cardinalities and
percentage renderings of ratios.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

_NUMBER = re.compile(r"\d+(?:\.\d+)?")
_SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+|\n+")
# A leading "1." / "2)" is list furniture, not a claim about the plan.
_LIST_MARKER = re.compile(r"^\s*\d{1,2}[.)]\s")

# Topics a drawing cannot settle. Mentioning them is fine; asserting them is not.
_UNVERIFIABLE = {
    "ventilation": ("ventilation", "extraction", "air change"),
    "insulation": ("insulation", "r-value", "u-value", "thermal"),
    "acoustics": ("acoustic", "soundproof", "sound transmission", "noise transfer"),
    "construction": ("wall construction", "stud", "load-bearing", "structural"),
    "legal status": ("habitable status", "building code", "code-compliant", "egress compliant"),
}
_ACTION_WORDS = ("confirm", "verify", "check", "ask", "consult", "cannot", "not assessable",
                 "unknown", "would need", "should be", "review")


@dataclass
class ValidationResult:
    ok: bool
    text: str
    rejected_sentences: list[dict[str, Any]] = field(default_factory=list)
    unverifiable_assertions: list[str] = field(default_factory=list)
    unaddressed_null_findings: list[str] = field(default_factory=list)
    allowed_number_count: int = 0

    def as_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "rejected_sentences": self.rejected_sentences,
            "unverifiable_assertions": self.unverifiable_assertions,
            "unaddressed_null_findings": self.unaddressed_null_findings,
            "allowed_number_count": self.allowed_number_count,
        }


def _canonical(value: float) -> str:
    """Normalise so 12, 12.0 and "12" all compare equal."""
    if value == int(value):
        return str(int(value))
    return f"{value:.4f}".rstrip("0").rstrip(".")


def allowed_numbers(payload: Any) -> set[str]:
    """Every number a sentence may legitimately contain."""
    allowed: set[str] = set()

    def add(value: float) -> None:
        allowed.add(_canonical(value))

    def walk(node: Any) -> None:
        if isinstance(node, bool) or node is None:
            return
        if isinstance(node, (int, float)):
            add(float(node))
            # Ratios are usually reported to a reader as percentages.
            if 0.0 <= float(node) <= 1.0:
                add(round(float(node) * 100))
            return
        if isinstance(node, str):
            for match in _NUMBER.findall(node):
                add(float(match))
            return
        if isinstance(node, dict):
            for value in node.values():
                walk(value)
            return
        if isinstance(node, (list, tuple)):
            # The cardinality of a list is a fact about the payload, so a
            # sentence may state it even though the digit is not in the JSON.
            add(len(node))
            for item in node:
                walk(item)

    walk(payload)
    return allowed


def split_sentences(text: str) -> list[str]:
    return [s.strip() for s in _SENTENCE_SPLIT.split(text) if s.strip()]


def check_numbers(text: str, payload: Any) -> tuple[str, list[dict[str, Any]], int]:
    """Drop sentences containing numbers with no provenance in the payload."""
    allowed = allowed_numbers(payload)
    kept: list[str] = []
    rejected: list[dict[str, Any]] = []

    for sentence in split_sentences(text):
        body = _LIST_MARKER.sub("", sentence)
        offending = [n for n in _NUMBER.findall(body) if _canonical(float(n)) not in allowed]
        if offending:
            rejected.append({"sentence": sentence, "numbers": sorted(set(offending))})
        else:
            kept.append(sentence)

    return " ".join(kept), rejected, len(allowed)


def check_unverifiable(text: str) -> list[str]:
    """Unverifiable topics must be phrased as actions, not assertions."""
    problems: list[str] = []
    for sentence in split_sentences(text):
        lowered = sentence.lower()
        for topic, keywords in _UNVERIFIABLE.items():
            if any(keyword in lowered for keyword in keywords):
                if not any(action in lowered for action in _ACTION_WORDS):
                    problems.append(f"{topic}: {sentence}")
    return problems


def check_null_findings(text: str, null_findings: list[str]) -> list[str]:
    """A null is a finding — flag the ones the narrative never mentions.

    Keyword overlap, not exact matching: the narrative should reword these, so
    the check looks for the distinctive terms rather than the sentence.
    """
    lowered = text.lower()
    stop = {
        "the", "a", "an", "no", "is", "are", "was", "were", "on", "in", "of", "for",
        "and", "this", "that", "it", "its", "has", "have", "not", "with", "any",
        "plan", "drawing", "room", "space", "printed",
    }
    unaddressed: list[str] = []
    for finding in null_findings:
        terms = [
            w for w in re.findall(r"[a-z]{4,}", finding.lower()) if w not in stop
        ]
        if terms and not any(term in lowered for term in terms):
            unaddressed.append(finding)
    return unaddressed


def validate(text: str, payload: Any, null_findings: list[str] | None = None) -> ValidationResult:
    cleaned, rejected, allowed_count = check_numbers(text, payload)
    unverifiable = check_unverifiable(cleaned)
    unaddressed = check_null_findings(cleaned, null_findings or [])
    return ValidationResult(
        ok=not rejected,
        text=cleaned,
        rejected_sentences=rejected,
        unverifiable_assertions=unverifiable,
        unaddressed_null_findings=unaddressed,
        allowed_number_count=allowed_count,
    )
