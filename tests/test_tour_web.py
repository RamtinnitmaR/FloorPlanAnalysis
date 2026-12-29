"""The tour's routes: an agent makes one, a buyer sees it, and nobody else edits it."""

from __future__ import annotations

import io
import json
import re
from pathlib import Path

import pytest

pytest.importorskip("fastapi")

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from PIL import Image  # noqa: E402

from floorplan_analysis.survey.web.app import create_app as survey_app  # noqa: E402
from floorplan_analysis.tour.store import TourStore, view_id_of  # noqa: E402
from floorplan_analysis.tour.web.app import create_app  # noqa: E402

SAMPLE = json.loads(
    (Path(__file__).parent.parent / "samples" / "survey-example.json").read_text()
)


def _photo(shade: int = 90, size=(2048, 1024)) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", size, (shade, 120, 140)).save(out, "JPEG")
    return out.getvalue()


@pytest.fixture
def store(tmp_path):
    return TourStore(tmp_path / "tours")


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.delenv("FPA_TOUR_TOKEN", raising=False)
    monkeypatch.delenv("FPA_TOUR_URL", raising=False)
    with TestClient(create_app(tmp_path / "tours"), follow_redirects=False) as test_client:
        yield test_client


def _start(client, draft=SAMPLE) -> str:
    response = client.post("/tours", data={"title": "خانه", "draft": json.dumps(draft) if draft else ""})
    assert response.status_code == 303
    return response.headers["location"]


def _upload(client, base: str, room: str = "", data: bytes | None = None, **headers):
    return client.post(
        f"{base}/photos", data={"room_id": room}, headers=headers,
        files={"files": ("room.jpg", data or _photo(), "image/jpeg")},
    )


def _tour(store, base: str):
    return store.by_edit_id(base.rsplit("/", 1)[-1])


# --- from an empty tour to a buyer --------------------------------------------


def test_the_whole_walk_from_empty_to_published(client, store):
    base = _start(client)
    assert "هنوز عکسی اضافه نشده" in client.get(base).text

    assert _upload(client, base, "s11").headers["location"].endswith("?scene=p1")
    _upload(client, base, "s01", _photo(10))
    page = client.get(f"{base}?scene=p1").text
    assert "این عکس رو به کدام طرف است؟" in page

    door = re.search(r'name="landmark" value="(\w+)" class="chip">درِ اتاق خواب اصلی', page)
    moved = client.post(f"{base}/align", data={"scene": "p1", "landmark": door[1], "yaw": "25", "pitch": "-3"})
    # Back on the same photograph, still looking the same way.
    assert moved.headers["location"].endswith("?scene=p1&yaw=25.00&pitch=-3.00")

    view_id = view_id_of(base.rsplit("/", 1)[-1])
    assert client.get(f"/v/{view_id}").status_code == 404
    client.post(f"{base}/publish", data={"on": "1"})

    assert client.get(f"/v/{view_id}").status_code == 200
    sent = client.get(f"/v/{view_id}/tour.json").json()
    assert [(link["to"], round(link["yaw"])) for link in sent["scenes"][0]["links"]] == [("p2", 25)]
    image = client.get(sent["scenes"][0]["images"]["1024"])
    assert image.headers["content-type"] == "image/jpeg"
    # `FpaTour.mount` in a host's own page draws these with WebGL, which refuses
    # a picture from another origin unless that origin says it may.
    assert image.headers["access-control-allow-origin"] == "*"


def test_a_tour_without_a_plan_still_works(client, store):
    base = _start(client, draft=None)
    _upload(client, base)
    _upload(client, base, data=_photo(20))
    client.post(f"{base}/link", data={"scene": "p1", "to": "p2", "yaw": "12", "pitch": "-15"})
    client.post(f"{base}/publish", data={"on": "1"})
    sent = client.get(f"/v/{view_id_of(base.rsplit('/', 1)[-1])}/tour.json").json()
    assert sent["plan"] is None
    assert sent["scenes"][0]["links"][0]["to"] == "p2"


def test_every_button_on_the_page_is_wired_to_something(client, store):
    base = _start(client)
    _upload(client, base, "s11")
    _upload(client, base, "s01", _photo(10))
    at = {"scene": "p1", "yaw": "40", "pitch": "-5"}
    for path, data in (
        ("move", {**at, "x": "6", "y": "7"}),
        ("start-view", {**at, "first": "1"}),
        ("link", {**at, "to": "p2"}),
        ("unlink", {**at, "to": "p2"}),
        ("info", {**at, "title": "پکیج نو"}),
        ("order", {"scene": "p1", "step": "1"}),
        ("room", {"scene": "p1", "room_id": "s08"}),
        ("settings", {"title": "عنوان تازه"}),
    ):
        assert client.post(f"{base}/{path}", data=data).status_code == 303, path
    tour = _tour(store, base)
    scene = tour.scene("p1")
    assert (tour.title, tour.start) == ("عنوان تازه", "p1")
    assert [s.id for s in tour.scenes] == ["p2", "p1"]
    assert (scene.start_yaw, scene.room_id, scene.hidden_links) == (40, "s08", ["p2"])
    assert client.get(base).status_code == 200

    # The page must not offer a form that posts to a route which is not there.
    known = {path.rsplit("/", 1)[-1] for path in client.app.openapi()["paths"] if "/e/{" in path}
    offered = set(re.findall(rf'action="{re.escape(base)}/([\w-]+)"', client.get(base).text))
    assert offered and offered <= known

    client.post(f"{base}/remove", data={"scene": "p1"})
    assert [s.id for s in _tour(store, base).scenes] == ["p2"]
    assert not list(store.images(tour).glob(f"{scene.image}-*"))


def test_a_camera_cannot_be_dragged_through_a_wall(client, store):
    base = _start(client)
    _upload(client, base, "s11")
    client.post(f"{base}/move", data={"scene": "p1", "x": "-50", "y": "900"})
    tour = _tour(store, base)
    room, scene = tour.plan.room("s11"), tour.scenes[0]
    assert room.x0 < scene.x < room.x1 and room.y0 < scene.y < room.y1


def test_a_refused_photograph_says_why(client):
    base = _start(client)
    bad = _photo(size=(1600, 1200))
    assert "عکس معمولی" in _upload(client, base, "s01", bad).text
    answer = _upload(client, base, "s01", bad, **{"X-Requested-With": "fpa"})
    assert answer.status_code == 400 and "عکس معمولی" in answer.json()["problems"][0]


def test_correcting_a_sweep_replaces_its_files(client, store):
    base = _start(client)
    _upload(client, base, "s01", _photo(size=(5000, 1500)))
    before = _tour(store, base).scenes[0]
    assert before.sweep
    client.post(f"{base}/sweep", data={"scene": "p1", "hfov": "300"})
    tour = _tour(store, base)
    assert tour.scenes[0].hfov == 300 and tour.scenes[0].image != before.image
    assert not list(store.images(tour).glob(f"{before.image}-*"))
    # And again: the kept copy has to have been kept again.
    client.post(f"{base}/sweep", data={"scene": "p1", "hfov": "200"})
    assert _tour(store, base).scenes[0].hfov == 200


# --- who may see what ---------------------------------------------------------


def test_the_public_link_edits_nothing(client):
    base = _start(client)
    _upload(client, base, "s01")
    client.post(f"{base}/publish", data={"on": "1"})
    edit_id = base.rsplit("/", 1)[-1]
    view_id = view_id_of(edit_id)

    for path in (f"/v/{view_id}", f"/v/{view_id}/tour.json"):
        assert edit_id not in client.get(path).text
    assert client.get(f"/e/{view_id}").status_code == 404
    assert client.post(f"/e/{view_id}/publish", data={"on": ""}).status_code == 404


def test_a_draft_tour_shows_its_photographs_to_nobody(client, store):
    base = _start(client)
    _upload(client, base, "s01")
    image = _tour(store, base).scenes[0].image
    view_id = view_id_of(base.rsplit("/", 1)[-1])
    assert client.get(f"/v/{view_id}/img/{image}-1024.jpg").status_code == 404
    assert client.get(f"{base}/img/{image}-1024.jpg").status_code == 200


@pytest.mark.parametrize("name", ["../tour.json", "..%2Ftour.json", "tour.json", "x" * 20 + "-1024.jpg"])
def test_an_image_name_cannot_reach_the_tour_file(client, name):
    base = _start(client)
    _upload(client, base, "s01")
    client.post(f"{base}/publish", data={"on": "1"})
    response = client.get(f"/v/{view_id_of(base.rsplit('/', 1)[-1])}/img/{name}")
    assert "edit_id" not in response.text


def test_the_uncropped_original_of_a_sweep_is_not_served(client, store):
    base = _start(client)
    _upload(client, base, "s01", _photo(size=(5000, 1500)))
    image = _tour(store, base).scenes[0].image
    assert (store.images(_tour(store, base)) / f"{image}-source.jpg").exists()
    assert client.get(f"{base}/img/{image}-source.jpg").status_code == 404


def test_the_edit_page_keeps_its_address_to_itself(client):
    headers = client.get(_start(client)).headers
    assert headers["referrer-policy"] == "no-referrer"
    assert headers["cache-control"] == "no-store"
    assert "noindex" in headers["x-robots-tag"]


# --- the application that owns the listings -----------------------------------


@pytest.fixture
def locked(tmp_path):
    app = create_app(tmp_path / "tours", token="s3cret", public_url="https://tour.example.ir/")
    with TestClient(app, follow_redirects=False) as test_client:
        yield test_client


def test_a_host_makes_a_tour_for_a_listing_and_finds_it_again(locked):
    key = {"Authorization": "Bearer s3cret"}
    made = locked.post("/api/tours", headers=key, json={
        "title": "واحد ۱۲", "property_id": "listing-42", "draft": SAMPLE,
    })
    assert made.status_code == 201
    made = made.json()
    assert made["view_url"].startswith("https://tour.example.ir/v/")
    assert made["edit_url"].startswith("https://tour.example.ir/e/")

    found = locked.get("/api/tours", params={"property_id": "listing-42"}, headers=key).json()
    assert found == [made]
    assert locked.get("/api/tours", params={"property_id": "other"}, headers=key).json() == []


def test_with_a_token_set_strangers_cannot_make_tours(locked):
    assert locked.post("/api/tours", json={}).status_code == 401
    assert locked.post("/api/tours", json={}, headers={"Authorization": "Bearer nope"}).status_code == 401
    assert locked.get("/api/tours").status_code == 401
    assert "problem=key" in locked.post("/tours", data={"key": "nope"}).headers["location"]


def test_edit_links_are_never_listed_without_a_token(client):
    assert client.get("/api/tours").status_code == 403


def test_it_can_live_under_a_prefix(tmp_path):
    host = FastAPI()
    host.mount("/tour", create_app(tmp_path / "tours"))
    with TestClient(host, follow_redirects=False) as client:
        base = client.post("/tour/tours", data={}).headers["location"]
        assert base.startswith("/tour/e/")
        _upload(client, base)
        client.post(f"{base}/publish", data={"on": "1"})
        page = client.get(f"/tour/v/{view_id_of(base.rsplit('/', 1)[-1])}").text
        for path in re.findall(r'(?:src|href)="(/[^"]+)"', page):
            assert client.get(path).status_code == 200, path


# --- a plan from the photographs ------------------------------------------------


BOX = [[1.5, -1.2], [1.5, 1.2], [-1.5, 1.2], [-1.5, -1.2]]


@pytest.fixture
def bare(client):
    """A tour that nobody has a plan for, with two photographs in it."""
    base = client.post("/tours", data={"title": "بی‌نقشه"}).headers["location"]
    _upload(client, base, "")
    _upload(client, base, "")
    return base


def test_a_plan_grows_out_of_what_the_agent_marks(client, store, bare):
    assert _tour(store, bare).plan is None
    client.post(f"{bare}/names", data={"ids": ["p1", "p2"], "labels": ["راهرو", "حمام"]})
    for scene in ("p1", "p2"):
        answer = client.post(f"{bare}/shape", data={
            "scene": scene, "outline": json.dumps(BOX), "ceiling": .85, "yaw": 12, "pitch": -4})
        # Back to the photograph, still looking the same way.
        assert answer.headers["location"].endswith(f"scene={scene}&yaw=12.00&pitch=-4.00")
    client.post(f"{bare}/passage", data={"scene": "p1", "to": "p2", "yaw": 90, "kind": "pocket_door"})
    page = client.get(f"{bare}?scene=p2").text
    assert "این در به «راهرو» می‌رود" in page
    client.post(f"{bare}/passage", data={"scene": "p2", "to": "p1", "yaw": 0})
    tour = _tour(store, bare)
    assert [r.name for r in tour.plan.rooms] == ["راهرو", "حمام"]
    # The kind of door is one fact, however many sides it was marked from.
    assert [d.kind for d in tour.plan.doors] == ["pocket_door"]
    client.post(f"{bare}/window", data={"scene": "p1", "yaw": -90})
    assert [w.room for w in _tour(store, bare).plan.windows] == ["p1"]
    client.post(f"{bare}/window", data={"scene": "p1", "clear": 1})
    client.post(f"{bare}/passage", data={"scene": "p2", "remove": tour.scenes[1].passages[0].id})
    tour = _tour(store, bare)
    assert tour.plan.windows == [] and [r.name for r in tour.plan.rooms] == ["راهرو"]


def test_the_server_offers_a_first_outline(client, bare):
    found = client.get(f"{bare}/guess", params={"scene": "p1"}).json()
    assert len(found["outline"]) == 4 and found["ceiling"] > 0
    assert client.get(f"{bare}/guess", params={"scene": "p9"}).status_code == 404


@pytest.mark.parametrize("outline", ["nonsense", "[[1,2],[3]]", '[["a","b"]]', "7"])
def test_a_broken_outline_is_an_answer_and_not_a_crash(client, store, bare, outline):
    answer = client.post(f"{bare}/shape", data={"scene": "p1", "outline": outline})
    assert answer.status_code == 400
    assert _tour(store, bare).plan is None


def test_the_camera_height_is_typed_in_centimetres(client, store, bare):
    client.post(f"{bare}/settings", data={"height_cm": 165})
    assert _tour(store, bare).camera_height_m == pytest.approx(1.65)


def test_ordinary_photographs_reach_the_buyer_and_can_be_taken_back(client, store, bare):
    files = [("files", ("a.jpg", _photo(size=(2400, 1600)), "image/jpeg"))]
    client.post(f"{bare}/pictures", data={"scene": "p1"}, files=files)
    client.post(f"{bare}/publish", data={"on": 1})
    tour = _tour(store, bare)
    here = f"/v/{view_id_of(tour.edit_id)}"
    sent = client.get(f"{here}/tour.json").json()["pictures"]
    assert [p["scene"] for p in sent] == ["p1"]
    assert client.get(sent[0]["url"]).status_code == client.get(sent[0]["thumb"]).status_code == 200
    client.post(f"{bare}/pictures", data={"scene": "p1", "remove": tour.pictures[0].id})
    assert client.get(sent[0]["url"]).status_code == 404
    bad = client.post(f"{bare}/pictures", data={"scene": "p1"},
                      files=[("files", ("a.txt", b"hello", "image/jpeg"))])
    assert bad.status_code == 400 and "نیست" in bad.text


# --- beside the survey --------------------------------------------------------


def test_a_survey_leads_to_its_own_tour_and_back_to_the_same_one(tmp_path):
    app = survey_app(tmp_path / "drafts", tours=tmp_path / "tours")
    with TestClient(app, follow_redirects=False) as client:
        where = client.post("/start", data={"resume": json.dumps(SAMPLE)}).headers["location"]
        assert f'action="{where}/tour"' in client.get(f"{where}/report").text
        first = client.post(f"{where}/tour").headers["location"]
        assert first.startswith("/e/")
        assert client.post(f"{where}/tour").headers["location"] == first
        assert "پذیرایی" in client.get(first).text


def test_the_token_guards_tours_beside_a_survey_too(tmp_path, monkeypatch):
    monkeypatch.setenv("FPA_TOUR_TOKEN", "let-me-in")
    app = survey_app(tmp_path / "drafts", tours=tmp_path / "tours")
    with TestClient(app, follow_redirects=False) as client:
        assert client.post("/api/tours", json={}).status_code == 401
        good = {"Authorization": "Bearer let-me-in"}
        assert client.post("/api/tours", json={}, headers=good).status_code == 201


def test_the_survey_alone_does_not_mention_tours(tmp_path):
    with TestClient(survey_app(tmp_path / "drafts"), follow_redirects=False) as client:
        where = client.post("/start", data={"resume": json.dumps(SAMPLE)}).headers["location"]
        assert "تور مجازی" not in client.get(f"{where}/report").text


def test_refreshing_the_plan_follows_the_survey_and_keeps_the_photographs(tmp_path):
    app = survey_app(tmp_path / "drafts", tours=tmp_path / "tours")
    store = TourStore(tmp_path / "tours")
    with TestClient(app, follow_redirects=False) as client:
        where = client.post("/start", data={"resume": json.dumps(SAMPLE)}).headers["location"]
        base = client.post(f"{where}/tour").headers["location"]
        _upload(client, base, "s01")
        client.post(f"{where}/add", data={"space_type": "office", "from_id": "s11", "opening": "swing_door"})
        assert len(_tour(store, base).plan.rooms) == len(SAMPLE["spaces"])
        client.post(f"{base}/plan")
        tour = _tour(store, base)
        assert len(tour.plan.rooms) == len(SAMPLE["spaces"]) + 1
        assert tour.scenes[0].room_id == "s01"
