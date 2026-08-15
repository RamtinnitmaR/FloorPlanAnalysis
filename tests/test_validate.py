"""The numeric-provenance validator — the check that stops hallucinated dimensions."""

from __future__ import annotations

from floorplan_analysis.validate import (
    allowed_numbers,
    check_null_findings,
    check_numbers,
    check_unverifiable,
    validate,
)

PAYLOAD = {
    "plan": {"printed_overall_dimensions": ["64'-0\"", "49'-0\""]},
    "derived": {
        "daylit_ratio": 0.83,
        "bedroom_ids": ["s01", "s02", "s03"],
        "spaces": [
            {"id": "s01", "dimension": {"area_sqm": 14.89, "width_mm": 3759}},
        ],
    },
    "scores": {"overall": {"score": 78.5}},
}


def test_allowed_set_includes_literal_numbers():
    allowed = allowed_numbers(PAYLOAD)
    assert "14.89" in allowed
    assert "3759" in allowed
    assert "78.5" in allowed


def test_allowed_set_includes_numbers_embedded_in_strings():
    """A dimension string like 64'-0" contributes 64 and 0."""
    allowed = allowed_numbers(PAYLOAD)
    assert "64" in allowed
    assert "49" in allowed


def test_allowed_set_includes_list_cardinalities():
    """'3 bedrooms' is a fact about the payload even though no 3 appears in it."""
    assert "3" in allowed_numbers(PAYLOAD)


def test_allowed_set_includes_percentage_renderings():
    """A reader sees 0.83 as 83%."""
    assert "83" in allowed_numbers(PAYLOAD)


def test_hallucinated_dimension_is_rejected():
    text = "The master suite measures 14.89 square metres. The kitchen measures 21.4 square metres."
    kept, rejected, _ = check_numbers(text, PAYLOAD)
    assert len(rejected) == 1
    assert "21.4" in rejected[0]["numbers"]
    assert "21.4" not in kept
    assert "14.89" in kept


def test_supported_sentences_survive_intact():
    text = "Three bedrooms sit on this level. The plan scores 78.5 overall."
    kept, rejected, _ = check_numbers(text, PAYLOAD)
    assert rejected == []
    assert kept == text


def test_integer_and_float_forms_compare_equal():
    payload = {"count": 3.0}
    kept, rejected, _ = check_numbers("There are 3 rooms.", payload)
    assert rejected == []
    assert kept


def test_list_markers_are_not_treated_as_claims():
    text = "1. The plan scores 78.5 overall."
    _, rejected, _ = check_numbers(text, PAYLOAD)
    assert rejected == []


def test_unverifiable_topic_asserted_is_flagged():
    problems = check_unverifiable("The wall construction provides good acoustic separation.")
    assert problems


def test_unverifiable_topic_phrased_as_an_action_passes():
    problems = check_unverifiable(
        "Confirm the wall construction with the builder, since acoustic performance "
        "cannot be read from a drawing."
    )
    assert problems == []


def test_null_findings_the_narrative_ignored_are_reported():
    findings = [
        "No north arrow appears on the drawing.",
        "No total floor area is printed on the drawing.",
    ]
    text = "The drawing carries no north arrow, so orientation is assumed."
    unaddressed = check_null_findings(text, findings)
    assert len(unaddressed) == 1
    assert "total floor area" in unaddressed[0]


def test_validate_reports_ok_and_strips_bad_sentences():
    text = (
        "The plan scores 78.5 overall. "
        "The garage measures 99.9 square metres. "
        "Three bedrooms open off the hall."
    )
    result = validate(text, PAYLOAD, null_findings=[])
    assert result.ok is False
    assert "99.9" not in result.text
    assert "78.5" in result.text
    assert "Three bedrooms" in result.text
    assert result.rejected_sentences[0]["numbers"] == ["99.9"]


def test_validate_is_ok_on_clean_text():
    result = validate("Three bedrooms open off the hall.", PAYLOAD, null_findings=[])
    assert result.ok is True
    assert result.rejected_sentences == []
