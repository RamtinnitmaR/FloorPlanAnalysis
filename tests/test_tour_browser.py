"""The viewer and the editor in a real browser, on a real GPU API.

Two pieces of arithmetic have to agree here and nothing outside a browser can
say whether they do: the shader decides which pixel of the photograph lands
where on the screen, and `project` decides where on the screen an arrow goes.
If they disagree by a sign, every arrow floats somewhere near its door, the
page looks finished, and it is wrong. So the first test paints a dot into a
photograph, asks for an arrow on the dot, and looks at the colour under it.
"""

from __future__ import annotations

import asyncio
import base64
import io
import json
import math
import shutil
import threading
import time

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("uvicorn")
pytest.importorskip("websockets")

from PIL import Image, ImageDraw  # noqa: E402

from floorplan_analysis.tour import edit, images  # noqa: E402
from floorplan_analysis.tour.model import Tour  # noqa: E402
from floorplan_analysis.tour.plan import snapshot  # noqa: E402
from floorplan_analysis.tour.store import TourStore, view_id_of  # noqa: E402

from .test_survey_drag import CHROME, Browser, _free_port  # noqa: E402
from .test_tour import flat  # noqa: E402

pytestmark = pytest.mark.skipif(CHROME is None, reason="no Chrome to drive")

BACKGROUND, DOT = (40, 90, 160), (250, 40, 30)
DOT_AT = (48.0, -14.0)


def _panorama(dot: bool) -> bytes:
    image = Image.new("RGB", (4096, 2048), BACKGROUND)
    if dot:
        x, y = (DOT_AT[0] / 360 + 0.5) * 4096, (0.5 - DOT_AT[1] / 180) * 2048
        ImageDraw.Draw(image).ellipse([x - 40, y - 40, x + 40, y + 40], fill=DOT)
    out = io.BytesIO()
    image.save(out, "JPEG", quality=95)
    return out.getvalue()


@pytest.fixture(scope="module")
def template(tmp_path_factory):
    """Hall, kitchen, bedroom: photographed once, copied for every test."""
    root = tmp_path_factory.mktemp("tour-template")
    store = TourStore(root)
    tour = store.create(Tour(edit_id="", plan=snapshot(*flat()), published=True))
    for room, dot in (("h", True), ("k", False), ("b", False)):
        edit.add_photo(tour, images.ingest(_panorama(dot), store.images(tour)), room_id=room)
    tour.scenes[1].heading = tour.scenes[2].heading = 0.0
    edit.place_link(tour, tour.scenes[0], "p2", *DOT_AT)
    store.save(tour)
    return root, tour.edit_id


@pytest.fixture
def site(template, tmp_path, monkeypatch):
    import uvicorn

    from floorplan_analysis.tour.web.app import create_app

    monkeypatch.delenv("FPA_TOUR_TOKEN", raising=False)
    root, edit_id = template
    shutil.copytree(root, tmp_path / "tours")
    port = _free_port()
    server = uvicorn.Server(uvicorn.Config(
        create_app(tmp_path / "tours"), host="127.0.0.1", port=port, log_level="error"
    ))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    while not server.started:
        time.sleep(0.02)
    here = f"http://127.0.0.1:{port}"
    yield {
        "view": f"{here}/v/{view_id_of(edit_id)}", "edit": f"{here}/e/{edit_id}",
        "tour": lambda: TourStore(tmp_path / "tours").by_edit_id(edit_id),
        "save": TourStore(tmp_path / "tours").save,
        "images": TourStore(tmp_path / "tours").folder(view_id_of(edit_id)) / "img",
    }
    server.should_exit = True
    thread.join(timeout=5)


@pytest.fixture(scope="module")
def browser():
    # No GPU on a build machine; SwiftShader is the same API done in software.
    driver = Browser("--enable-unsafe-swiftshader", "--use-angle=swiftshader")
    yield driver
    driver.close()


def drive(browser: Browser, url: str, steps, before: str | None = None):
    """Open `url`, wait for the photograph, then run `steps(run)` against it."""
    class Page:
        def __init__(self, socket):
            self.socket = socket

        async def js(self, expression: str):
            return await browser._eval(self.socket, expression)

        async def until(self, expression: str):
            for _ in range(200):
                if value := await self.js(expression):
                    return value
                await asyncio.sleep(0.05)
            raise AssertionError(f"never happened: {expression}")

        async def look(self, yaw: float, pitch: float):
            await self.js(f"window.fpaTour.lookAt({yaw}, {pitch})")
            await self.until(
                f"Math.abs(fpaTour.view().yaw - ({yaw})) < .01 && "
                f"Math.abs(fpaTour.view().pitch - ({pitch})) < .01"
            )
            await asyncio.sleep(0.1)

        async def colour(self, x: float, y: float):
            shot = await browser._send(self.socket, "Page.captureScreenshot", {
                "format": "png", "clip": {"x": x - 2, "y": y - 2, "width": 4, "height": 4, "scale": 1},
            })
            with Image.open(io.BytesIO(base64.b64decode(shot["data"]))) as image:
                return image.convert("RGB").getpixel((2, 2))

        async def drag(self, start, end):
            await browser._gesture(self.socket, start, end)

    async def run():
        async with await browser._session() as socket:
            if before:
                await browser._send(socket, "Page.enable")
                added = await browser._send(
                    socket, "Page.addScriptToEvaluateOnNewDocument", {"source": before})
            await browser._send(socket, "Page.navigate", {"url": "about:blank"})
            await browser._open(socket, url)
            page = Page(socket)
            try:
                await page.until("window.fpaTour && fpaTour.view().scene")
                return await steps(page)
            finally:
                if before:
                    await browser._send(
                        socket, "Page.removeScriptToEvaluateOnNewDocument", added)

    return asyncio.run(run())


ARROW = """(function () {
  var r = document.querySelector('.ft-link[data-to="p2"]').getBoundingClientRect();
  return [r.left, r.top];
})()"""


@pytest.mark.parametrize("away", [(0, 0), (-22, 16), (25, -20)])
def test_an_arrow_is_drawn_on_the_spot_it_points_at(site, browser, away):
    async def steps(page):
        await page.look(DOT_AT[0] + away[0], DOT_AT[1] + away[1])
        x, y = await page.js(ARROW)
        # Everything but the photograph out of the way.
        await page.js("document.head.insertAdjacentHTML('beforeend', "
                      "'<style>.ft > *:not(.ft-stage), .ft-marks { visibility: hidden }</style>')")
        return await page.colour(x, y), await page.colour(x, y + 150)

    on, off = drive(browser, site["view"] + "#p1", steps)
    assert on == pytest.approx(DOT, abs=30)
    assert off == pytest.approx(BACKGROUND, abs=30)


def test_tapping_an_arrow_walks_to_the_room_it_names(site, browser):
    async def steps(page):
        await page.look(*DOT_AT)
        x, y = await page.js(ARROW)
        await page.drag((x, y), (x, y))  # a press and a release: a tap
        await page.until("fpaTour.view().scene === 'p2'")
        return (await page.js("document.querySelector('.ft-room').textContent"),
                await page.js("location.hash"))

    name, address = drive(browser, site["view"] + "#p1", steps)
    assert name.startswith("آشپزخانه") and address == "#p2"


def test_dragging_looks_around_and_never_counts_as_a_tap(site, browser):
    async def steps(page):
        await page.look(*DOT_AT)
        x, y = await page.js(ARROW)
        before = await page.js("fpaTour.view()")
        # Starting right on the arrow, which is where a thumb often starts.
        await page.drag((x, y), (x - 160, y))
        return before, await page.js("fpaTour.view()")

    before, after = drive(browser, site["view"] + "#p1", steps)
    assert after["scene"] == "p1"
    # Pull the photograph left and you see what was to the right.
    assert after["yaw"] > before["yaw"] + 5


def test_you_come_through_a_door_facing_the_way_you_were_walking(site, browser):
    async def steps(page):
        await page.look(90, 0)
        await page.js("document.querySelector('.ft-link[data-to=\"p1\"]').click()")
        await page.until("fpaTour.view().scene === 'p1'")
        return await page.js("fpaTour.view().yaw")

    tour = site["tour"]()
    # From the kitchen, east into the hall, whose photograph faces south.
    tour.scenes[0].heading = 180.0
    site["save"](tour)
    assert drive(browser, site["view"] + "#p2", steps) == pytest.approx(-90, abs=1)


def test_an_agent_aligns_a_photograph_by_looking_at_a_door(site, browser):
    async def steps(page):
        await page.look(33, -4)
        await page.js("document.querySelector('[data-view] [name=landmark]').click()")
        await page.until("location.search.indexOf('yaw=') > 0")
        await page.until("window.fpaTour && fpaTour.view().scene")
        return await page.js("fpaTour.view()")

    after = drive(browser, site["edit"] + "?scene=p1", steps)
    scene = site["tour"]().scenes[0]
    # The first landmark of the hall is the kitchen, due west of it.
    assert scene.heading == pytest.approx(-90 - 33, abs=0.1)
    # And the page came back looking the same way.
    assert (after["yaw"], after["pitch"]) == pytest.approx((33, -4), abs=0.1)


def test_without_webgl_the_rooms_can_still_be_seen(site, browser):
    async def steps(page):
        await page.until("(document.querySelector('.ft-strip img') || {}).naturalWidth > 0")
        await page.js("document.querySelectorAll('.ft-thumb')[1].click()")
        return await page.js("document.querySelector('.ft-room').textContent")

    name = drive(browser, site["view"] + "#p1", steps,
                 before="HTMLCanvasElement.prototype.getContext = function () { return null; };")
    assert name.startswith("آشپزخانه")


def test_a_host_page_hears_which_room_is_being_looked_at(site, browser):
    """What lets the application that embedded it learn which rooms matter."""
    source = (
        "if (window === window.top) window.heard = [];"
        "window.addEventListener('message', function (e) {"
        "  if (window.heard && e.data.type === 'fpa:tour') heard.push(e.data); });"
    )

    async def steps(page):
        await page.js("window.fpaTour.goTo('p1')")
        await page.js(
            "(function () { var f = document.createElement('iframe'); f.style.width = '800px';"
            f" f.style.height = '500px'; f.src = {json.dumps(site['view'] + '#p3')};"
            " document.body.prepend(f); })()")
        return await page.until("heard.length && heard[0]")

    event = drive(browser, site["view"] + "#p1", steps, before=source)
    assert (event["event"], event["scene"], event["name"]) == ("enter", "p3", "اتاق خواب")


# --- the room's outline, pulled into place --------------------------------------

BOX = [(1.5, -1.2), (1.5, 1.2), (-1.5, 1.2), (-1.5, -1.2)]
GRIP = """(function (corner, up) {
  var n = document.querySelectorAll('.fs-grip')[corner * 2 + up];
  return n.style.display ? null : [Number(n.getAttribute('cx')), Number(n.getAttribute('cy'))]
    .map(function (v, i) { return v + document.querySelector('.ft-stage').getBoundingClientRect()[i ? 'top' : 'left']; });
})(%d, %d)"""


@pytest.fixture
def unplanned(site):
    """The same photographs in a tour that has no plan, one room shaped."""
    tour = site["tour"]()
    tour.plan = None
    for scene, name in zip(tour.scenes, ("راهرو", "آشپزخانه", "اتاق خواب")):
        scene.label, scene.links = name, []
        scene.room_id = scene.heading = scene.x = scene.y = None
    assert edit.set_shape(tour, tour.scenes[0], BOX, 0.8)
    edit.add_picture(tour, tour.scenes[0], images.ingest_picture(_panorama(False), site["images"]))
    edit.add_picture(tour, tour.scenes[1], images.ingest_picture(_panorama(True), site["images"]))
    site["save"](tour)
    return site


async def _editing(page):
    await page.until("document.querySelector('[data-mode=done]') && "
                     "!document.querySelector('[data-mode=done]').hidden")
    await page.js("document.querySelector('[data-do=edit]').click()")


@pytest.mark.parametrize("up", [0, 1], ids=["floor", "ceiling"])
def test_pulling_a_corner_moves_two_walls_and_keeps_the_room_square(unplanned, browser, up):
    # Corner 0 is ahead and to the right. The one on the ceiling is the same
    # corner, for when a sofa stands in front of the one on the floor.
    height = 0.8 if up else -1.0
    target = (2.0, -1.6)

    def look(point):
        return math.degrees(math.atan2(point[0], -point[1])), \
            math.degrees(math.atan(height / math.hypot(*point)))

    async def steps(page):
        await _editing(page)
        await page.look(50, look(BOX[0])[1] * 0.8)
        start = await page.js(GRIP % (0, up))
        end = await page.js("(function () { var p = fpaTour.project(%f, %f), "
                            "r = document.querySelector('.ft-stage').getBoundingClientRect();"
                            "return [p[0] + r.left, p[1] + r.top]; })()" % look(target))
        await page.drag(tuple(start), tuple(end))
        turned = await page.js("fpaTour.view().yaw")
        await page.js("document.querySelector('[data-do=save]').click()")
        await page.until("location.search.indexOf('yaw=') > 0")
        return turned

    assert drive(browser, unplanned["edit"] + "?scene=p1", steps) == pytest.approx(50, abs=.1)
    saved = unplanned["tour"]().scenes[0].outline
    assert saved[0] == pytest.approx(target, abs=0.05)
    assert saved[1] == pytest.approx((target[0], BOX[1][1]), abs=0.05)
    assert saved[2] == pytest.approx(BOX[2], abs=0.05)
    assert saved[3] == pytest.approx((BOX[3][0], target[1]), abs=0.05)


def test_a_room_that_is_not_a_box_is_tapped_corner_by_corner(unplanned, browser):
    room = [(2, -1.5), (2, 2), (-1, 2), (-1, 0.5), (-2.2, 0.5), (-2.2, -1.5)]

    async def steps(page):
        await _editing(page)
        await page.js("document.querySelector('[data-do=tap]').click()")
        for i, (x, y) in enumerate(room):
            # Every other one on the ceiling: whichever can be seen will do.
            height = 0.8 if i % 2 else -1.0
            await page.look(math.degrees(math.atan2(x, -y)),
                            math.degrees(math.atan(height / math.hypot(x, y))))
            await page.js("document.querySelector('[data-do=corner]').click()")
        await page.js("document.querySelector('[data-do=finish]').click()")
        await page.until("location.search.indexOf('yaw=') > 0")

    drive(browser, unplanned["edit"] + "?scene=p1", steps)
    tour = unplanned["tour"]()
    for got, want in zip(tour.scenes[0].outline, room):
        assert got == pytest.approx(want, abs=0.03)
    assert tour.plan.rooms[0].area_sqm == pytest.approx((3.5 * 4.2 - 1.2 * 1.5) * 2.25, abs=.3)


def test_a_new_photograph_is_met_with_a_guess(unplanned, browser):
    async def steps(page):
        await page.until("!document.querySelector('[data-mode=pull]').hidden")
        return await page.js("[document.querySelectorAll('.fs-grip').length, "
                             "document.getElementById('size').textContent]")

    grips, size = drive(browser, unplanned["edit"] + "?scene=p2", steps)
    assert grips == 8 and "متر مربع" in size


def test_the_photographs_of_a_room_open_from_the_room(unplanned, browser):
    async def steps(page):
        await page.js("document.querySelector('.ft-shots').click()")
        first = await page.js("document.querySelector('.ft-gallery-name').textContent")
        await page.js("document.querySelector('.ft-step-next').click()")
        await page.until("document.querySelector('.ft-gallery-name').textContent.indexOf('آشپزخانه') === 0")
        await page.js("document.querySelector('.ft-visit').click()")
        await page.until("fpaTour.view().scene === 'p2'")
        return first, await page.js("document.querySelector('.ft-gallery') === null")

    first, closed = drive(browser, unplanned["view"] + "#p1", steps)
    assert first.startswith("راهرو") and closed
