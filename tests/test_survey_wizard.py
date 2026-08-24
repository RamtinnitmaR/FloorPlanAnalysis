"""Phases 2 and 3: the checklist, the measurement modes, and the walk-through.

The wizard is driven here by a scripted frontend rather than by stdin, which is
the whole reason `session.run` takes a `Frontend` instead of calling `input()`.
The same script would drive a browser.
"""

from __future__ import annotations

import pytest

from floorplan_analysis.normalize import parse_dimension
from floorplan_analysis.survey import checklist, measure, script, session
from floorplan_analysis.survey.model import (
    SurveyConnection,
    SurveyDraft,
    SurveyEntry,
    SurveySpace,
    WindowGroup,
)


# --- a frontend that answers from a list -------------------------------------


class ScriptedUI:
    """Replays canned answers. Raises rather than blocking when it runs dry."""

    def __init__(self, answers: list) -> None:
        self.answers = list(answers)
        self.said: list[str] = []

    def _next(self, what: str):
        if not self.answers:
            raise AssertionError(f"wizard asked for {what} but the script ran out")
        return self.answers.pop(0)

    def choose(self, question, choices, *, skip=None):
        answer = self._next(f"a choice among {[c.value for c in choices]}")
        assert answer is None or answer in {c.value for c in choices}, (
            f"{answer!r} is not on offer: {[c.value for c in choices]}"
        )
        return answer

    def choose_many(self, question, choices):
        return self._next("several choices")

    def confirm(self, question, *, default=None):
        return self._next("a yes/no")

    def number(self, question, *, minimum=0.0, maximum=None, skip=True):
        return self._next("a number")

    def text(self, question, *, skip=True):
        return self._next("some text")

    def say(self, message, *, kind="info"):
        self.said.append(message)


# --- measurement -------------------------------------------------------------


def test_stride_from_height_is_plausible():
    assert measure.stride_from_height(175) == pytest.approx(0.726, abs=0.001)


def test_stride_rejects_a_height_in_metres():
    """A common slip: typing 1.75 instead of 175."""
    with pytest.raises(measure.CalibrationError):
        measure.stride_from_height(1.75)


def test_stride_from_walk():
    assert measure.stride_from_walk(4.0, 6) == pytest.approx(0.667, abs=0.001)


def test_paced_room_round_trips_through_the_parser():
    stride = measure.stride_from_height(175)
    width = measure.paces_to_m(5, stride)
    length = measure.paces_to_m(6, stride)
    dimension = parse_dimension(measure.format_sides(width, length))
    assert dimension.source == "printed"
    assert dimension.area_sqm == pytest.approx(width * length, abs=0.05)


def test_apportion_splits_the_listing_area():
    shares = measure.apportion(120.0, ["reception", "bedroom", "bedroom", "kitchen"])
    assert len(shares) == 4
    assert sum(shares.values()) == pytest.approx(120.0, abs=0.5)
    # The reception is weighted above a bedroom, so it must come out larger.
    assert shares["0"] > shares["1"]


def test_apportion_of_nothing_is_empty():
    assert measure.apportion(120.0, []) == {}


# --- checklist ---------------------------------------------------------------


def _minimal_draft() -> SurveyDraft:
    return SurveyDraft(
        spaces=[
            SurveySpace(id="s01", type="foyer", envelope_checked=True),
            SurveySpace(
                id="s02", type="bedroom", width_m=3.0, length_m=4.0,
                provenance="measured", envelope_checked=True,
                windows=[WindowGroup(wall="south", count=1)],
                exterior_walls=["south"],
            ),
            SurveySpace(
                id="s03", type="bedroom", width_m=3.0, length_m=3.5,
                provenance="measured", envelope_checked=True,
                windows=[WindowGroup(wall="south", count=1)],
                exterior_walls=["south"],
            ),
        ],
        connections=[
            SurveyConnection(from_id="s01", to_id="s02", kind="swing_door"),
            SurveyConnection(from_id="s01", to_id="s03", kind="swing_door"),
        ],
        entries=[SurveyEntry(space_id="s01", role="front")],
        north_known=True,
    )


def test_unmeasured_bedrooms_without_a_master_is_a_blocker():
    draft = _minimal_draft()
    for space in draft.of_type("bedroom"):
        space.width_m = space.length_m = None

    texts = [g.text for g in checklist.blockers(draft)]
    assert any("حریم خصوصی" in t for t in texts)


def test_measured_bedrooms_downgrade_the_master_gap_to_a_warning():
    """`_pick_master` can fall back to the largest area, so it is not fatal."""
    draft = _minimal_draft()
    gaps = [g for g in checklist.check(draft) if "اتاق خواب اصلی" in g.text]
    assert gaps and all(g.severity == "warning" for g in gaps)


def test_a_named_master_removes_the_gap_entirely():
    draft = _minimal_draft()
    draft.by_id("s02").is_master = True
    assert not [g for g in checklist.check(draft) if "اتاق خواب اصلی" in g.text]


def test_missing_front_door_is_a_blocker():
    draft = _minimal_draft()
    draft.entries.clear()
    assert any("ورودی اصلی" in g.text for g in checklist.blockers(draft))


def test_orphan_space_is_flagged():
    draft = _minimal_draft()
    draft.spaces.append(SurveySpace(id="s04", type="storage", envelope_checked=True))
    assert any("وصل نیستند" in g.text for g in checklist.check(draft))


def test_unchecked_envelope_is_flagged():
    draft = _minimal_draft()
    draft.by_id("s02").envelope_checked = False
    assert any("پنجره دارد یا نه" in g.text for g in checklist.check(draft))


def test_unknown_north_is_only_advisory():
    draft = _minimal_draft()
    draft.north_known = False
    north = [g for g in checklist.check(draft) if "شمال" in g.text]
    assert north and all(g.severity == "info" for g in north)


def test_empty_draft_blocks():
    assert any("هیچ فضایی" in g.text for g in checklist.blockers(SurveyDraft()))


def test_a_complete_draft_has_no_blockers(apartment_draft):
    assert checklist.blockers(apartment_draft) == []


def test_render_says_so_when_nothing_is_missing():
    assert "کامل است" in checklist.render([])


# --- the walk-through --------------------------------------------------------


@pytest.fixture
def apartment_draft() -> SurveyDraft:
    from .test_survey_compile import apartment as _apartment

    return _apartment.__wrapped__()


def test_a_scripted_walk_through_produces_a_scoreable_draft():
    """Front door into a hall, one bedroom off it, then done."""
    ui = ScriptedUI(
        [
            "apartment",          # property type
            None,                 # listing area: skipped
            True,                 # north known
            "foyer",              # entry lands in a foyer
            None, False,          #   its size: skipped; no window
            "bedroom",            # next space
            "swing_door",         #   how they got in
            "measured",           #   measurement method
            3.0, 4.0,             #   width, length
            True,                 #   has a window
            ["south"],            #   which walls
            2,                    #   how many
            False,                #   no built-in wardrobe
            None,                 # next space: done
            None,                 # level change: skipped
            None,                 # notes: skipped
        ]
    )

    draft = session.run(ui)

    assert [s.type for s in draft.spaces] == ["foyer", "bedroom"]
    assert draft.entry_id("front") == "s01"
    assert draft.connections[0].kind == "swing_door"

    bedroom = draft.by_id("s02")
    assert bedroom.width_m == 3.0 and bedroom.length_m == 4.0
    assert bedroom.provenance == "measured"
    assert bedroom.windows == [WindowGroup(wall="south", count=2)]
    assert bedroom.exterior_walls == ["south"]
    # Sole bedroom, so the master is settled without asking.
    assert bedroom.is_master is True


def test_entry_straight_into_the_reception_warns_on_the_spot():
    ui = ScriptedUI(
        [
            "apartment", None, True,
            "reception",  # straight into the guest room
            None, False,  #   size skipped, no window
            None,         # done adding spaces
            None, None,   # level change, notes
        ]
    )
    session.run(ui)
    assert any("هشتی" in message for message in ui.said)


def test_pacing_calibrates_once_and_reuses_the_stride():
    ui = ScriptedUI(
        [
            "apartment", None, True,
            "foyer", None, False,
            "bedroom", "swing_door",
            "paced", 175,        # first paced room triggers calibration
            4, 5,
            False,               # no window
            False,               # no wardrobe
            # Second bedroom: same type as an existing space, so now the label
            # question does get asked.
            "bedroom", None, "s01", "swing_door",
            "paced",             # stride already known: no calibration question
            4, 4,
            False, False,
            None,                # done
            "s02",               # which bedroom is the master
            # The shape question, which only appears from three spaces up. The
            # only wizard test with a flat that big, so the only one that sees it.
            None,                # skipped: draw it as a rectangle
            None, None,
        ]
    )
    draft = session.run(ui)

    assert draft.layout_shape_asked, "skipping the shape question still answers it"
    assert draft.layout_notches == []
    assert draft.step_length_m == pytest.approx(0.726, abs=0.001)
    assert draft.by_id("s02").provenance == "paced"
    assert draft.by_id("s03").provenance == "paced"
    assert ui.answers == [], "the script should be fully consumed"


def test_apportioned_area_needs_confirmation():
    ui = ScriptedUI(
        [
            "apartment", 100.0, True,
            "foyer", None, False,
            "reception", "cased_opening",
            "apportioned",
            True,          # accept the proposal
            False,         # no window
            None,          # done
            None, None,
        ]
    )
    draft = session.run(ui)

    reception = draft.by_id("s02")
    assert reception.provenance == "apportioned"
    assert reception.area_sqm and reception.area_sqm > 0


def test_rejecting_the_apportioned_area_downgrades_it_to_an_estimate():
    ui = ScriptedUI(
        [
            "apartment", 100.0, True,
            "foyer", None, False,
            "reception", "cased_opening",
            "apportioned",
            False,         # "no, that's not right"
            32.0,          # their own figure
            False,
            None,
            None, None,
        ]
    )
    draft = session.run(ui)

    reception = draft.by_id("s02")
    assert reception.provenance == "estimated"
    assert reception.area_sqm == 32.0


def test_skipping_the_window_question_leaves_the_envelope_unchecked():
    """Distinct from answering "no windows" — the checklist must send them back."""
    ui = ScriptedUI(
        [
            "apartment", None, True,
            "foyer", None, False,
            "bedroom", "swing_door",
            None,      # measurement: skipped
            None,      # window question: skipped, not answered "no"
            # Asked now where it used to be swallowed: windows and built-ins
            # were one function, so skipping the window question silently
            # skipped this one too. They are separate questions about separate
            # things, and the canvas has to be able to offer either alone.
            False,     # no built-in wardrobe
            None,      # done
            None, None,
        ]
    )
    draft = session.run(ui)

    assert draft.by_id("s02").envelope_checked is False
    assert any("پنجره دارد یا نه" in g.text for g in checklist.check(draft))


def test_the_walk_through_ends_with_the_checklist():
    ui = ScriptedUI(["apartment", None, True, "foyer", None, False, None, None, None])
    session.run(ui)
    assert any("جا مانده" in m or "کامل است" in m for m in ui.said)


# --- script integrity --------------------------------------------------------


def test_every_space_choice_maps_to_a_real_type():
    from floorplan_analysis.schemas import SpaceType
    from typing import get_args

    valid = set(get_args(SpaceType))
    for choice in script.SPACE_CHOICES:
        assert script.space_type_of(choice.value) in valid, choice.value


def test_every_opening_choice_is_a_real_kind():
    from floorplan_analysis.schemas import OpeningKind
    from typing import get_args

    valid = set(get_args(OpeningKind))
    for choice in script.OPENING_CHOICES:
        assert choice.value in valid, choice.value


def test_the_four_dangerous_distinctions_all_carry_a_hint():
    """The pairs an ordinary person uses interchangeably, from the spec."""
    hinted = {c.value for c in script.SPACE_CHOICES if c.hint}
    for value in ("living", "hall", "reception", "bathroom", "toilet", "storage", "closet"):
        assert value in hinted, f"{value} needs disambiguating text"
