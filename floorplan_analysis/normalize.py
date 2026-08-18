"""Deterministic dimension parsing. No model involved.

    parse_dimension("۳٫۵۰ در ۴٫۲۰ متر")
      -> Dimension(width_mm=3500, length_mm=4200, area_sqm=14.7, source="printed")

Iranian plans print metres with a Persian decimal ("۳٫۵۰ × ۴٫۲۰"), centimetres
("۳۵۰ × ۴۲۰"), or millimetres, and use «در» as often as «×». Persian and Arabic
digits, the Persian decimal separator, and the Persian unit tokens are all
normalised to a Latin metric form before parsing. Imperial formats still parse,
because a plan drawn abroad still has to go through this.

Note on rounding: the area is computed from the *rounded* millimetre values, not
from the full-precision ones. Full precision gives 14.8955 -> 14.90; the spec's
worked example says 14.89, which is what you get from 3759 x 3962. Rounding
first is therefore the correct reading, and the golden test pins it.

Every failure is returned with a reason rather than swallowed. The accumulated
failure list is the OCR quality metric.
"""

from __future__ import annotations

import re

from .fa import to_latin_digits
from .schemas import Dimension

MM_PER_FOOT = 304.8
MM_PER_INCH = 25.4

_ABSENT = Dimension(width_mm=None, length_mm=None, area_sqm=None, source="absent")

# Typographic variants that show up in OCR of printed plans.
_UNICODE_MAP = {
    "′": "'", "’": "'", "‘": "'",   # prime, curly quotes
    "″": '"', "”": '"', "“": '"',   # double prime, curly quotes
    "×": "x", "✕": "x", "✖": "x",   # multiplication signs
    "*": "x",                       # keyboard-typed plans
    "‌": " ",                  # ZWNJ, e.g. سانتی‌متر
    "‏": " ", "‎": " ",   # RTL/LTR marks around numbers
    "–": "-", "—": "-", "−": "-",   # dashes, minus
    " ": " ", " ": " ", " ": " ",   # non-breaking spaces
}

# Longest first so "mm" is not matched as "m" and "میلی متر" not as "متر".
_UNIT_TOKENS: tuple[tuple[str, float], ...] = (
    ("millimetres", 1.0), ("millimeters", 1.0), ("metres", 1000.0),
    ("meters", 1000.0), ("feet", MM_PER_FOOT), ("inches", MM_PER_INCH),
    ("میلی متر", 1.0), ("میلیمتر", 1.0), ("سانتی متر", 10.0), ("سانتیمتر", 10.0),
    ("متر", 1000.0),
    ("م.م", 1.0), ("س.م", 10.0),
    ("mm", 1.0), ("cm", 10.0), ("ft", MM_PER_FOOT), ("in", MM_PER_INCH),
    ("m", 1000.0), ("م", 1000.0),
)

# «در» is the Persian multiplication word: «۳ در ۴». It needs whitespace around
# it so it cannot split a word that happens to contain those two letters.
_SEPARATOR = re.compile(r"(?:\s*x\s*|\s+در\s+)", re.IGNORECASE)
_PARENTHETICAL = re.compile(r"\([^)]*\)")
_FEET_INCHES = re.compile(r"^(\d+(?:\.\d+)?)\s*'\s*-?\s*(\d+(?:\.\d+)?)\s*\"?$")
_FEET_ONLY = re.compile(r"^(\d+(?:\.\d+)?)\s*'$")
_INCHES_ONLY = re.compile(r"^(\d+(?:\.\d+)?)\s*\"$")
_BARE = re.compile(r"^(\d+(?:\.\d+)?)$")

# Below this, a bare unitless number cannot be a room dimension in any unit, so
# guessing would be worse than admitting we do not know.
_BARE_FLOOR = 100.0
# A bare number in this range cannot be millimetres — 999mm is under a metre —
# and Iranian plans that drop the unit are almost always printing centimetres
# ("۳۵۰ × ۴۲۰"). Above it, the same convention means millimetres.
_BARE_CM_CEILING = 1000.0

# A bare decimal in this range is metres: «۴٫۲۰ × ۳٫۵۰» is how a metric plan
# writes a room, and no other unit makes a 4.2 plausible. One such component is
# enough to fix the unit for the whole string, so «۲٫۵ × ۳» reads as metres too.
_DECIMAL_METRE = re.compile(r"^\d{1,2}\.\d+$")
_DECIMAL_METRE_MAX = 30.0

# Iranian plans often print a room's متراژ instead of its two sides. That is a
# real printed area — worth keeping as one — but it is not a width, so it must
# not fall through to the length parser.
_AREA_ONLY = re.compile(
    r"^(?:مساحت|متراژ|زیربنا)?\s*[:：]?\s*"
    r"(\d+(?:\.\d+)?)\s*"
    r"(?:متر\s*مربع|مترمربع|مترمربّع|م\s*2|م²|m\s*2|m²|sq\.?\s*m|sqm)\s*$",
    re.IGNORECASE,
)

# «حدود ۳ متر» / «تقریباً» — the Persian hedges, alongside the English ones.
_HEDGE = re.compile(
    r"(\b(approx\.?|about|circa|ca\.?)\b|حدودا?ً?|تقریبا?ً?|قریب به)",
    re.IGNORECASE,
)


# A comma sitting between digits is a decimal separator that has been misread.
# «٫» (U+066B, the Persian decimal separator) and «،» (U+060C, the Persian
# comma) are nearly the same glyph, and OCR confuses them constantly — a real
# extraction pass returned «۳،۲۰ در ۳،۵۰» for a plan printed «۳٫۲۰ در ۳٫۵۰», and
# every dimension on the sheet failed to parse.
#
# Two digits or fewer after the comma is a decimal; exactly three is thousands
# grouping. That is the only ambiguity, and room dimensions never need the
# second reading, but stripping it first costs nothing and keeps «۱،۲۰۰» honest.
_THOUSANDS_COMMA = re.compile(r"(?<=\d),(?=\d{3}(?!\d))")
_DECIMAL_COMMA = re.compile(r"(?<=\d),(?=\d{1,2}(?!\d))")


def _normalise(text: str) -> str:
    # Persian/Arabic digits and the Persian decimal separator first: everything
    # downstream — the regexes, the unit hints, float() — expects Latin digits.
    text = to_latin_digits(text)
    text = _THOUSANDS_COMMA.sub("", text)
    text = _DECIMAL_COMMA.sub(".", text)
    for src, dst in _UNICODE_MAP.items():
        text = text.replace(src, dst)
    text = _PARENTHETICAL.sub(" ", text)
    text = _HEDGE.sub(" ", text)
    text = text.replace("~", " ").replace("±", " ").replace("≈", " ")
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
        # No unit anywhere — read the magnitude, per the convention above.
        if value >= _BARE_CM_CEILING:
            return value                    # millimetres
        if value >= _BARE_FLOOR:
            return value * 10.0             # centimetres
        return None
    return None


def _reads_as_metres(part: str) -> bool:
    part = part.strip().rstrip(".").strip()
    return bool(_DECIMAL_METRE.match(part)) and float(part) <= _DECIMAL_METRE_MAX


def parse_dimension_verbose(text: str | None) -> tuple[Dimension, str | None]:
    """Parse, returning (dimension, failure_reason). Reason is None on success."""
    if text is None:
        return _ABSENT, None  # a genuine absence, not a parse failure
    if not text.strip():
        return _ABSENT, "رشته‌ی ابعاد خالی است"

    cleaned = _normalise(text)

    if m := _AREA_ONLY.match(cleaned):
        area = round(float(m.group(1)), 2)
        if area <= 0:
            return _ABSENT, f"متراژ نامعتبر در {text!r}"
        return (
            Dimension(width_mm=None, length_mm=None, area_sqm=area, source="printed"),
            None,
        )

    body, unit_factor = _extract_unit_hint(cleaned)
    parts = [p for p in _SEPARATOR.split(body) if p.strip()]

    if not parts:
        return _ABSENT, f"هیچ جزء عددی در {text!r} یافت نشد"
    if len(parts) > 2:
        return _ABSENT, (
            f"حداکثر دو جزء انتظار می‌رفت، {len(parts)} جزء در {text!r} دیده شد"
        )

    if unit_factor is None and any(_reads_as_metres(p) for p in parts):
        unit_factor = 1000.0

    values = [_parse_component(p, unit_factor) for p in parts]
    if any(v is None or v <= 0 for v in values):
        return _ABSENT, f"قالب ابعاد {text!r} شناخته نشد"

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
