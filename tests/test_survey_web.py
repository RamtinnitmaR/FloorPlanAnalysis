"""Phase 5: the walk-through in a browser.

The interesting claim to test is not that the pages render — it is that the web
frontend and the terminal one drive the *same* flow. `session.py` was written
against a protocol precisely so there would not be two copies of the question
order, and the way that promise breaks is quietly: someone adds a question to
one path and not the other. So the last test here runs one script through both
frontends and demands the same draft comes out.
"""

from __future__ import annotations

import json

import pytest

pytest.importorskip("fastapi")

from fastapi.testclient import TestClient  # noqa: E402

from floorplan_analysis.survey.model import SurveyDraft  # noqa: E402
from floorplan_analysis.survey.web.app import create_app  # noqa: E402
from floorplan_analysis.survey.web.sessions import Prompt, parse_answer  # noqa: E402


@pytest.fixture
def client(tmp_path):
    with TestClient(create_app(tmp_path / "surveys")) as test_client:
        yield test_client


def _visit_id(response) -> str:
    return response.headers["location"].rsplit("/", 1)[-1]


def _start(client) -> str:
    return _visit_id(client.post("/start", data={}, follow_redirects=False))


def _answer(client, visit_id: str, **fields):
    """Post one answer and land back on the next question."""
    return client.post(f"/v/{visit_id}", data=fields, follow_redirects=False)


# --- form parsing ------------------------------------------------------------


def test_an_empty_field_is_a_skip_not_a_zero():
    """`session.py` branches on None everywhere; "" or 0 would take a real path."""
    assert parse_answer(Prompt("number", "q"), {"answer": ""}) is None
    assert parse_answer(Prompt("text", "q"), {"answer": "  "}) is None
    assert parse_answer(Prompt("choose", "q"), {"answer": ""}) is None


def test_persian_digits_are_accepted_in_a_number_field():
    assert parse_answer(Prompt("number", "q"), {"answer": "۳٫۵"}) == 3.5


def test_confirm_falls_back_to_the_default_when_nothing_was_picked():
    assert parse_answer(Prompt("confirm", "q", default=True), {"answer": None}) is True
    assert parse_answer(Prompt("confirm", "q", default=False), {"answer": None}) is False
    assert parse_answer(Prompt("confirm", "q"), {"answer": "yes"}) is True


def test_choose_many_always_yields_a_list():
    assert parse_answer(Prompt("choose_many", "q"), {"answers": []}) == []
    assert parse_answer(Prompt("choose_many", "q"), {"answers": ["north"]}) == ["north"]


# --- the pages ---------------------------------------------------------------


def test_the_home_page_offers_a_new_visit(client):
    body = client.get("/").text
    assert "برداشت پلان" in body
    assert 'action="/start"' in body


def test_starting_a_visit_lands_on_the_first_question(client):
    visit_id = _start(client)
    page = client.get(f"/v/{visit_id}").text
    # The flow's first question, straight out of `script.Q_PROPERTY`.
    assert "این ملک چیست؟" in page
    assert "آپارتمان" in page


def test_reloading_does_not_skip_a_question(client):
    """A refresh must show the same question, not consume the next one."""
    visit_id = _start(client)
    first = client.get(f"/v/{visit_id}").text
    again = client.get(f"/v/{visit_id}").text
    assert first == again


def test_an_unknown_visit_goes_home(client):
    response = client.get("/v/nope", follow_redirects=False)
    assert response.status_code == 303
    assert response.headers["location"] == "/"


def test_notices_are_shown_with_the_question_they_belong_to(client):
    """Entering through the reception warns on the spot, in `session._entry`."""
    visit_id = _start(client)
    _answer(client, visit_id, answer="apartment")   # property type
    _answer(client, visit_id, answer="")            # listing area: skipped
    _answer(client, visit_id, answer="yes")         # north known
    _answer(client, visit_id, answer="reception")   # straight into the guest room

    assert "هشتی" in client.get(f"/v/{visit_id}").text


# --- a whole visit, end to end -----------------------------------------------


WALK = [
    {"answer": "apartment"},        # property type
    {"answer": ""},                 # listing area skipped
    {"answer": "yes"},              # north known
    {"answer": "foyer"},            # entry lands in a foyer
    {"answer": ""},                 #   size skipped
    {"answer": "no"},               #   no window
    {"answer": "bedroom"},          # next space
    {"answer": "swing_door"},       #   how they got in
    {"answer": "measured"},         #   measurement method
    {"answer": "3"},                #   width
    {"answer": "4"},                #   length
    {"answer": "yes"},              #   has a window
    {"answers": ["south"]},         #   which wall
    {"answer": "2"},                #   how many
    {"answer": "no"},               #   no built-in wardrobe
    {"answer": ""},                 # done adding spaces
    {"answer": ""},                 # level change skipped
    {"answer": ""},                 # notes skipped
]


def test_a_whole_visit_produces_a_scored_draft(client):
    visit_id = _start(client)
    for step in WALK:
        _answer(client, visit_id, **step)

    done = client.get(f"/v/{visit_id}/done", follow_redirects=True)
    assert done.status_code == 200
    assert "نتیجه‌ی برداشت" in done.text

    draft = SurveyDraft.model_validate(
        json.loads(client.get(f"/v/{visit_id}/draft.json").text)
    )
    assert [s.type for s in draft.spaces] == ["foyer", "bedroom"]
    bedroom = draft.by_id("s02")
    assert (bedroom.width_m, bedroom.length_m) == (3.0, 4.0)
    assert bedroom.is_master is True          # sole bedroom, settled without asking
    assert [(w.wall, w.count) for w in bedroom.windows] == [("south", 2)]


def test_the_draft_is_on_disk_before_the_visit_ends(client, tmp_path):
    """The tab gets closed halfway. What was answered must survive that."""
    visit_id = _start(client)
    for step in WALK[:4]:
        _answer(client, visit_id, **step)

    saved = tmp_path / "surveys" / f"{visit_id}.json"
    assert saved.is_file()
    draft = SurveyDraft.model_validate(json.loads(saved.read_text()))
    assert draft.property_type == "apartment"
    assert draft.north_known is True


def test_pinning_a_room_changes_the_drawing_and_not_the_score(client):
    from floorplan_analysis.survey.score import score

    visit_id = _start(client)
    for step in WALK:
        _answer(client, visit_id, **step)

    before = SurveyDraft.model_validate(
        json.loads(client.get(f"/v/{visit_id}/draft.json").text)
    )
    client.post(
        f"/v/{visit_id}/pin",
        data={"space_id": "s02", "wall": "north"},
        follow_redirects=False,
    )
    after = SurveyDraft.model_validate(
        json.loads(client.get(f"/v/{visit_id}/draft.json").text)
    )

    assert [h.space_id for h in after.layout_hints] == ["s02"]
    assert score(before).overall.score == score(after).overall.score


def test_the_plan_image_is_a_png_or_a_readable_refusal(client):
    visit_id = _start(client)
    for step in WALK:
        _answer(client, visit_id, **step)

    response = client.get(f"/v/{visit_id}/plan.png")
    if response.status_code == 503:
        # Rendering extras absent: the page must say so in Persian rather than
        # serving a broken image.
        assert "نصب نیست" in response.text or "پیدا نشد" in response.text
    else:
        assert response.status_code == 200
        assert response.content[:8] == b"\x89PNG\r\n\x1a\n"


# --- the promise the protocol was written for --------------------------------


def test_the_web_and_the_terminal_drive_the_same_flow(client):
    """One script, two frontends, one draft.

    This is the whole reason `session.py` takes a `Frontend` instead of calling
    `input()`. If the web layer ever grows its own copy of the question order,
    this is what catches it.
    """
    from floorplan_analysis.survey import session

    from .test_survey_wizard import ScriptedUI

    scripted = ScriptedUI(
        [
            "apartment", None, True,
            "foyer", None, False,
            "bedroom", "swing_door",
            "measured", 3.0, 4.0,
            True, ["south"], 2, False,
            None, None, None,
        ]
    )
    by_terminal = session.run(scripted)

    visit_id = _start(client)
    for step in WALK:
        _answer(client, visit_id, **step)
    by_web = SurveyDraft.model_validate(
        json.loads(client.get(f"/v/{visit_id}/draft.json").text)
    )

    assert by_web.model_dump() == by_terminal.model_dump()
