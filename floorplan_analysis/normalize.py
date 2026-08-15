"""Deterministic dimension parsing. No model involved.

    parse_dimension("12'-4\\" X 13'-0\\"")
      -> Dimension(width_mm=3759, length_mm=3962, area_sqm=14.89, source="printed")

Note on rounding: the area is computed from the *rounded* millimetre values, not
from the full-precision ones. Full precision gives 14.8955 -> 14.90; the spec's
worked example says 14.89, which is what you get from 3759 x 3962. Rounding
first is therefore the correct reading, and the golden test pins it.

Every failure is returned with a reason rather than swallowed. The accumulated
failure list is the OCR quality metric.
"""

from __future__ import annotations

import re

from .schemas import Dimension

MM_PER_FOOT = 304.8
MM_PER_INCH = 25.4

_ABSENT = Dimension(width_mm=None, length_mm=None, area_sqm=None, source="absent")

# Typographic variants that show up in OCR of printed plans.
_UNICODE_MAP = {
    "′": "'", "’": "'", "‘": "'",   # prime, curly quotes
    "″": '"', "”": '"', "“": '"',   # double prime, curly quotes
    "×": "x", "✕": "x", "✖": "x",   # multiplication signs
    "–": "-", "—": "-", "−": "-",   # dashes, minus
    " ": " ", " ": " ", " ": " ",   # non-breaking spaces
}

# Longest first so "mm" is not matched as "m".
_UNIT_TOKENS: tuple[tuple[str, float], ...] = (
    ("millimetres", 1.0), ("millimeters", 1.0), ("metres", 1000.0),
    ("meters", 1000.0), ("feet", MM_PER_FOOT), ("inches", MM_PER_INCH),
    ("mm", 1.0), ("cm", 10.0), ("ft", MM_PER_FOOT), ("in", MM_PER_INCH),
    ("m", 1000.0),
)

_SEPARATOR = re.compile(r"\s*[x]\s*", re.IGNORECASE)
_PARENTHETICAL = re.compile(r"\([^)]*\)")
_FEET_INCHES = re.compile(r"^(\d+(?:\.\d+)?)\s*'\s*-?\s*(\d+(?:\.\d+)?)\s*\"?$")
_FEET_ONLY = re.compile(r"^(\d+(?:\.\d+)?)\s*'$")
_INCHES_ONLY = re.compile(r"^(\d+(?:\.\d+)?)\s*\"$")
_BARE = re.compile(r"^(\d+(?:\.\d+)?)$")

# Below this, a bare unitless number cannot be millimetres in any real room, so
# guessing would be worse than admitting we do not know.
_BARE_MM_FLOOR = 100.0


def _normalise(text: str) -> str:
    for src, dst in _UNICODE_MAP.items():
        text = text.replace(src, dst)
    text = _PARENTHETICAL.sub(" ", text)
    text = re.sub(r"\b(approx\.?|about|circa|ca\.?)\b", " ", text, flags=re.IGNORECASE)
    text = text.replace("~", " ").replace("±", " ")
    return re.sub(r"\s+", " ", text).strip()


def _extract_unit_hint(text: str) -> tuple[str, float | None]:
    """Strip a trailing unit token and return the multiplier it implies.

    The unit is usually written once, on the last component ("3.75 x 4.0 m"),
    so it is detected globally and applied to every bare number.
    """
    lowered = text.lower()
    for token, factor in _UNIT_TOKENS:
        if re.search(rf"(?<![a-z]){re.escape(token)}\s*$", lowered):
            return text[: len(text) - len(token)].rstrip(" ."), factor
    return text, None


def _parse_component(part: str, unit_factor: float | None) -> float | None:
    """One side of the dimension, in millimetres. None if unparseable."""
    part = part.strip().rstrip(".").strip()
    if not part:
        return None

    part, local_factor = _extract_unit_hint(part)
    factor = local_factor if local_factor is not None else unit_factor
    part = part.strip()

    if m := _FEET_INCHES.match(part):
        return float(m.group(1)) * MM_PER_FOOT + float(m.group(2)) * MM_PER_INCH
    if m := _FEET_ONLY.match(part):
        return float(m.group(1)) * MM_PER_FOOT
    if m := _INCHES_ONLY.match(part):
        return float(m.group(1)) * MM_PER_INCH
    if m := _BARE.match(part):
        value = float(m.group(1))
        if factor is not None:
            return value * factor
        # No unit anywhere. Plans that print bare numbers print millimetres.
        if value >= _BARE_MM_FLOOR:
            return value
        return None
    return None


def parse_dimension_verbose(text: str | None) -> tuple[Dimension, str | None]:
    """Parse, returning (dimension, failure_reason). Reason is None on success."""
    if text is None:
        return _ABSENT, None  # a genuine absence, not a parse failure
    if not text.strip():
        return _ABSENT, "empty dimension text"

    cleaned = _normalise(text)
    body, unit_factor = _extract_unit_hint(cleaned)
    parts = [p for p in _SEPARATOR.split(body) if p.strip()]

    if not parts:
        return _ABSENT, f"no numeric components in {text!r}"
    if len(parts) > 2:
        return _ABSENT, f"expected at most two components, found {len(parts)} in {text!r}"

    values = [_parse_component(p, unit_factor) for p in parts]
    if any(v is None or v <= 0 for v in values):
        return _ABSENT, f"unrecognised dimension format {text!r}"

    width_mm = round(values[0])
    if len(values) == 1:
        # A single printed dimension is real data, but yields no area.
        return (
            Dimension(width_mm=width_mm, length_mm=None, area_sqm=None, source="printed"),
            None,
        )

    length_mm = round(values[1])
    # Area from the rounded millimetres — see the module docstring.
    area_sqm = round((width_mm / 1000.0) * (length_mm / 1000.0), 2)
    return (
        Dimension(
            width_mm=width_mm, length_mm=length_mm, area_sqm=area_sqm, source="printed"
        ),
        None,
    )


def parse_dimension(text: str | None) -> Dimension:
    return parse_dimension_verbose(text)[0]


class DimensionLog:
    """Collects parse failures across a run. This list is the OCR quality metric."""

    def __init__(self) -> None:
        self.failures: list[str] = []

    def parse(self, text: str | None, space_id: str = "?") -> Dimension:
        dim, reason = parse_dimension_verbose(text)
        if reason:
            self.failures.append(f"{space_id}: {reason}")
        return dim
