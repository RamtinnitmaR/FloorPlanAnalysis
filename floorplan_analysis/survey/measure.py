"""Turning what a person can measure into a string the parser already accepts.

`normalize.py` is the only thing that reads a dimension, and it is deliberately
strict — a bare «۳ در ۴» is rejected because a number under 100 with no unit
could be anything. So rather than teach the parser about surveyed rooms, this
module emits the metric decimal form it already understands, and the round-trip
is a test rather than an assumption.

Four ways a visitor arrives at a number, in descending order of how much you
should trust it:

    measured     a laser or tape gave them the figure
    paced        they walked it and counted, against a calibrated stride
    estimated    they eyeballed the area
    apportioned  we divided the listing's متراژ and they said "about right"

Only the first is a fact about the building. The rest are the visitor's
judgement, which is worth recording but not worth laundering into something that
looks like a printed dimension — see `compile.py` for where that line is drawn.
"""

from __future__ import annotations

from .. import fa

# Anthropometric ratio: a person's comfortable stride is close to 0.415 of their
# height. Good to about ±10%, which is the difference between an 8.5 and an 11
# square metre bedroom only for rooms right on the boundary — and those are
# exactly the ones worth measuring properly.
STRIDE_RATIO = 0.415

# Guard rails on a calibration. Outside these the visitor has almost certainly
# mistyped their height in the wrong unit.
MIN_STRIDE_M = 0.45
MAX_STRIDE_M = 1.00

# Typical shares of an Iranian apartment's total area by space type, used only
# to *propose* a figure the visitor then confirms. They do not sum to 1: walls,
# and whatever the plan has that this table does not, take the remainder.
APPORTION_WEIGHTS: dict[str, float] = {
    "reception": 0.20,
    "living": 0.12,
    "bedroom": 0.11,
    "kitchen": 0.10,
    "dining": 0.08,
    "hall": 0.05,
    "foyer": 0.03,
    "bathroom": 0.03,
    "toilet": 0.015,
    "balcony": 0.03,
    "storage": 0.02,
    "closet": 0.015,
    "pantry": 0.015,
    "laundry": 0.02,
    "office": 0.09,
}


class CalibrationError(ValueError):
    """The stride length implied by the answer is not a stride length."""


def stride_from_height(height_cm: float) -> float:
    """Metres per pace for someone of this height."""
    stride = (height_cm / 100.0) * STRIDE_RATIO
    if not (MIN_STRIDE_M <= stride <= MAX_STRIDE_M):
        raise CalibrationError(
            f"قد {fa.num(height_cm)} سانتی‌متر طول قدمی خارج از محدوده می‌دهد "
            f"({fa.num(stride, 2)} متر). عدد را به سانتی‌متر وارد کنید."
        )
    return round(stride, 3)


def stride_from_walk(distance_m: float, paces: int) -> float:
    """Metres per pace, calibrated by walking a known distance.

    More accurate than the height ratio when the visitor has something of known
    length to walk — a 4 metre car, a corridor they know.
    """
    if paces <= 0 or distance_m <= 0:
        raise CalibrationError("مسافت و تعداد قدم باید بزرگ‌تر از صفر باشند.")
    stride = distance_m / paces
    if not (MIN_STRIDE_M <= stride <= MAX_STRIDE_M):
        raise CalibrationError(
            f"{fa.num(distance_m)} متر در {fa.num(paces)} قدم یعنی طول قدم "
            f"{fa.num(stride, 2)} متر، که باورپذیر نیست. دوباره بشمارید."
        )
    return round(stride, 3)


def paces_to_m(paces: float, stride_m: float) -> float:
    """A pace count as metres, rounded to the centimetre.

    Not rounded finer than that on purpose: pacing does not carry millimetre
    precision, and printing «۳٫۴۷۲ متر» would claim an accuracy the method does
    not have.
    """
    return round(paces * stride_m, 2)


def apportion(listing_area_sqm: float, space_types: list[str]) -> dict[str, float]:
    """Propose a per-space area from the listing total.

    Returns a figure per space *type occurrence*, keyed by position in the input
    list, scaled so the weights of the types actually present sum to the total.
    Never used without the visitor confirming each one.
    """
    weights = [APPORTION_WEIGHTS.get(t, 0.04) for t in space_types]
    total_weight = sum(weights)
    if total_weight <= 0:
        return {}
    return {
        str(i): round(listing_area_sqm * w / total_weight, 1)
        for i, w in enumerate(weights)
    }


# --- formatting --------------------------------------------------------------


def format_sides(width_m: float, length_m: float) -> str:
    """«۳٫۵۰ در ۴٫۲۰» — two sides in the metric decimal form.

    Two decimals always, including trailing zeros: `_DECIMAL_METRE` in the parser
    needs a fractional part to read a bare number as metres, so «۳ در ۴» would
    be rejected where «۳٫۰۰ در ۴٫۰۰» is not.
    """
    return f"{fa.to_fa_digits(f'{width_m:.2f}')} در {fa.to_fa_digits(f'{length_m:.2f}')}".replace(
        ".", "٫"
    )


def format_area(area_sqm: float) -> str:
    """«۲۸ متر مربع» — a متراژ, for a room the visitor only knows the area of."""
    rounded = round(area_sqm, 1)
    text = f"{rounded:.0f}" if rounded == int(rounded) else f"{rounded:.1f}"
    return f"{fa.to_fa_digits(text).replace('.', '٫')} متر مربع"


def format_dimension(
    width_m: float | None, length_m: float | None, area_sqm: float | None
) -> str | None:
    """The dimension string for a space, or None when there is nothing to print.

    Sides win over an area when both are known: they carry strictly more
    information, and the parser derives the area from them anyway.
    """
    if width_m is not None and length_m is not None:
        return format_sides(width_m, length_m)
    if area_sqm is not None:
        return format_area(area_sqm)
    return None
