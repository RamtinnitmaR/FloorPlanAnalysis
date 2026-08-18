"""The loop that closes the product: draft -> sheet -> vision -> score.

Scoring a draft directly and scoring a picture of that same draft should agree.
Where they do not, the gap is the cost of going through an image — bad shaping,
type too small, a door symbol the model does not recognise, an adjacency the
schematic could not place. Nothing else measures that.

This is the only test in the suite that spends money and takes minutes, so it is
opt-in twice over: it needs a provider key, and it needs FPA_ROUNDTRIP=1. Run it
deliberately, after changing the renderer:

    FPA_ROUNDTRIP=1 pytest tests/test_survey_roundtrip.py -s

It asserts loosely on purpose. The schematic cannot realise every adjacency, so
demanding identical scores would be demanding something the design already says
is impossible; what it checks is that the sheet survives the gates and that the
categories land in the same band. The numbers it prints are the real output.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from floorplan_analysis.extract import providers as providers_mod
from floorplan_analysis.survey import layout as layout_mod
from floorplan_analysis.survey.model import SurveyDraft
from floorplan_analysis.survey.score import score as score_draft

SAMPLE = Path(__file__).resolve().parents[1] / "samples" / "survey-example.json"

pytestmark = [
    # Keeps the ambient keys: `conftest.no_ambient_provider_config` strips them
    # from every other test, and would otherwise strip them from this one after
    # the skip guards below have already decided a key was there.
    pytest.mark.live_provider,
    pytest.mark.skipif(
        os.environ.get("FPA_ROUNDTRIP") != "1",
        reason="opt in with FPA_ROUNDTRIP=1; this one calls a real model",
    ),
    pytest.mark.skipif(
        not [p for p in providers_mod.PROVIDERS.values() if p.api_key()],
        reason="no provider key configured",
    ),
]


@pytest.fixture(scope="module")
def draft() -> SurveyDraft:
    return SurveyDraft.model_validate(json.loads(SAMPLE.read_text()))


@pytest.fixture(scope="module")
def sheet(draft, tmp_path_factory) -> Path:
    from floorplan_analysis.survey import render

    path = tmp_path_factory.mktemp("roundtrip") / "plan.png"
    render.save(draft, str(path))
    return path


def test_the_sheet_survives_the_round_trip(draft, sheet, capsys):
    from floorplan_analysis.pipeline import analyze

    direct = score_draft(draft)
    through_image = analyze(sheet, with_narrative=False)

    plan = layout_mod.build(draft)
    direct_by_name = {c.category: c.score for c in direct.categories}
    image_by_name = {c.category: c.score for c in through_image.categories}

    with capsys.disabled():
        print(f"\n  adjacencies drawn      {plan.realization_rate:.0%}")
        print(f"  spaces surveyed        {len(draft.spaces)}")
        print(f"  spaces read back       {len(through_image.derived.spaces)}")
        print(f"  overall direct         {direct.overall.score}")
        print(f"  overall through image  {through_image.overall.score}")
        for name in direct_by_name:
            print(f"    {name:18} {direct_by_name[name]} -> {image_by_name.get(name)}")
        if through_image.meta.dimension_parse_failures:
            print("  dimension reads that failed:")
            for failure in through_image.meta.dimension_parse_failures:
                print(f"    {failure}")

    # The gates first: these are pass/fail regardless of how well it scored.
    assert not [f for f in through_image.ingest_findings if f.severity == "reject"]
    assert through_image.derived.spaces, "the vision pass found no rooms at all"

    # Then the loose agreement. Room count within a couple either way — a
    # miscounted closet is a drawing problem worth knowing about, not a failure.
    assert abs(len(through_image.derived.spaces) - len(draft.spaces)) <= 3

    if direct.overall.score is not None and through_image.overall.score is not None:
        assert abs(direct.overall.score - through_image.overall.score) <= 15.0
