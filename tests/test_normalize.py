"""The dimension parser, format by format.

The first case is the spec's own worked example and pins the rounding order:
area comes from the rounded millimetres (3759 x 3962 = 14.89), not from full
precision (which gives 14.90).
"""

from __future__ import annotations

import pytest

from floorplan_analysis.normalize import (
    DimensionLog,
    parse_dimension,
    parse_dimension_verbose,
)

SPEC_EXAMPLE = "12'-4\" X 13'-0\""


def test_spec_worked_example():
    result = parse_dimension(SPEC_EXAMPLE)
    assert result.width_mm == 3759
    assert result.length_mm == 3962
    assert result.area_sqm == 14.89
    assert result.source == "printed"


@pytest.mark.parametrize(
    ("text", "width_mm", "length_mm"),
    [
        ("12'-4\" X 13'-0\"", 3759, 3962),
        ("12'-4\" x 13'-0\"", 3759, 3962),
        ("12'-4\" × 13'-0\"", 3759, 3962),
        ("3.75 x 4.0 m", 3750, 4000),
        ("3750 × 4000", 3750, 4000),
        ("4200 mm x 3600 mm", 4200, 3600),
        ("10'-6\" x 11'-3\"", 3200, 3429),
        # Typographic prime marks, as they come out of OCR.
        ("12′-4″ X 13′-0″", 3759, 3962),
        # A trailing note in parentheses is not part of the dimension.
        ("12'-4\" X 13'-0\" (CATHEDRAL)", 3759, 3962),
        ("approx 3.0 x 4.0 m", 3000, 4000),
    ],
)
def test_two_component_formats(text, width_mm, length_mm):
    result = parse_dimension(text)
    assert (result.width_mm, result.length_mm) == (width_mm, length_mm)
    assert result.source == "printed"


@pytest.mark.parametrize(
    ("text", "width_mm"),
    [
        ("12' 4\"", 3759),   # feet and inches, space-separated
        ("12.33'", 3758),    # decimal feet
        ("3.6 m", 3600),
    ],
)
def test_single_component_gives_width_but_no_area(text, width_mm):
    """One printed dimension is real data, but it yields no area."""
    result = parse_dimension(text)
    assert result.width_mm == width_mm
    assert result.length_mm is None
    assert result.area_sqm is None
    assert result.source == "printed"


@pytest.mark.parametrize(
    "text",
    [
        "illegible",
        "",
        "   ",
        "?? x ??",
        "12'-4\" X 13'-0\" X 9'-0\"",  # three components is not a room dimension
        "4 x 5",                        # bare, sub-100: ambiguous units, refuse to guess
    ],
)
def test_parse_failures_return_absent(text):
    result, reason = parse_dimension_verbose(text)
    assert result.source == "absent"
    assert result.width_mm is None
    assert result.area_sqm is None
    assert reason is not None


def test_none_is_absence_not_a_parse_failure():
    """A room with no printed dimension did not fail OCR — it has no dimension."""
    result, reason = parse_dimension_verbose(None)
    assert result.source == "absent"
    assert reason is None


def test_failure_log_records_only_real_failures():
    log = DimensionLog()
    log.parse(SPEC_EXAMPLE, "s01")
    log.parse(None, "s02")
    log.parse("smudged", "s03")
    assert len(log.failures) == 1
    assert "s03" in log.failures[0]
