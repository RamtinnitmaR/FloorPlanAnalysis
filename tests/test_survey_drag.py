"""Dragging, driven by a real browser.

The rest of the canvas is testable with `TestClient` because every correction
has a form behind it. Dragging is the one thing that is not: it is a pointer
gesture interpreted by a hundred and fifty lines of JavaScript, and no amount of
posting to routes says whether a finger can actually move a wall.

So this drives Chrome over the DevTools protocol. Two things keep it cheap:

  - it asserts on the **draft**, fetched over HTTP, rather than on pixels. What
    a gesture is supposed to do is change the survey, and that is a JSON
    document. Screenshots would be slower, larger and far more brittle.
  - it needs nothing installed. `websockets` already arrives with uvicorn, and
    the tests skip themselves when there is no Chrome to drive.

The third test is the one that matters most. Every room is an `<a>` and the
whole phase-6 interaction is built on tapping one, so a drag implementation that
swallows taps would be a bad trade. A click has to stay a click.
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import socket
import subprocess
import tempfile
import threading
import time
import urllib.request
from pathlib import Path

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("uvicorn")
websockets = pytest.importorskip("websockets")

CHROME = next(
    (
        path
        for path in (
            "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
            "/Applications/Chromium.app/Contents/MacOS/Chromium",
            shutil.which("google-chrome"),
            shutil.which("chromium"),
            shutil.which("chromium-browser"),
        )
        if path and os.path.exists(path)
    ),
    None,
)

pytestmark = pytest.mark.skipif(CHROME is None, reason="no Chrome to drive")


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


# --- the application under a real server -------------------------------------


class Site:
    """The survey app on a real port, because Chrome cannot talk to TestClient."""

    def __init__(self, store: Path):
        import uvicorn

        from floorplan_analysis.survey.web.app import create_app

        self.port = _free_port()
        self.base = f"http://127.0.0.1:{self.port}"
        self._server = uvicorn.Server(
            uvicorn.Config(
                create_app(store), host="127.0.0.1", port=self.port, log_level="error"
            )
        )
        self._thread = threading.Thread(target=self._server.run, daemon=True)

    def __enter__(self) -> "Site":
        self._thread.start()
        for _ in range(200):
            if self._server.started:
                return self
            time.sleep(0.05)
        raise RuntimeError("the server never came up")

    def __exit__(self, *_) -> None:
        self._server.should_exit = True
        self._thread.join(timeout=5)

    def post(self, path: str, fields: dict[str, str]) -> str:
        from urllib.parse import urlencode

        request = urllib.request.Request(
            self.base + path, urlencode(fields).encode()
        )
        with urllib.request.urlopen(request) as response:
            return response.geturl()

    def json(self, path: str) -> dict:
        with urllib.request.urlopen(self.base + path) as response:
            return json.loads(response.read().decode())


def _four_room_flat(site: Site) -> str:
    draft_id = site.post("/start", {}).rstrip("/").rsplit("/", 1)[-1]
    for index, space_type in enumerate(("foyer", "reception", "kitchen", "bedroom")):
        fields = {"space_type": space_type}
        if index:
            fields.update(from_id=f"s{index:02d}", opening="swing_door")
        site.post(f"/p/{draft_id}/add", fields)
    for index in range(1, 5):
        room = f"s{index:02d}"
        site.post(f"/p/{draft_id}/answer",
                  {"group": "size_method", "room": room, "method": "measured"})
        site.post(f"/p/{draft_id}/answer",
                  {"group": "size_measured", "room": room,
                   "width": "3", "length": "4"})
    return draft_id


# --- the browser --------------------------------------------------------------


class Browser:
    """Just enough of the DevTools protocol to move a finger."""

    def __init__(self, *flags: str):
        self.profile = tempfile.mkdtemp(prefix="fpa-chrome-")
        self.port = _free_port()
        self.process = subprocess.Popen(
            [
                CHROME, "--headless=new", "--disable-gpu", "--no-first-run",
                "--no-default-browser-check", "--disable-extensions",
                "--disable-background-networking", "--window-size=900,1400",
                f"--user-data-dir={self.profile}",
                f"--remote-debugging-port={self.port}",
                *flags,
                "about:blank",
            ],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        self.websocket_url = self._wait_for_target()
        self._next_id = 0

    def _wait_for_target(self) -> str:
        deadline = time.time() + 30
        while time.time() < deadline:
            try:
                with urllib.request.urlopen(
                    f"http://127.0.0.1:{self.port}/json/list", timeout=1
                ) as response:
                    targets = json.loads(response.read().decode())
                for target in targets:
                    if target.get("type") == "page":
                        return target["webSocketDebuggerUrl"]
            except Exception:  # noqa: BLE001 - it is simply not up yet
                pass
            time.sleep(0.2)
        raise RuntimeError("Chrome never offered a page to drive")

    def close(self) -> None:
        self.process.terminate()
        try:
            self.process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.process.kill()
        shutil.rmtree(self.profile, ignore_errors=True)

    # --- the protocol ---------------------------------------------------------

    async def _session(self):
        return await websockets.connect(self.websocket_url, max_size=None)

    async def _send(self, socket, method: str, params: dict | None = None):
        self._next_id += 1
        message_id = self._next_id
        await socket.send(
            json.dumps({"id": message_id, "method": method, "params": params or {}})
        )
        while True:
            message = json.loads(await socket.recv())
            if message.get("id") == message_id:
                if "error" in message:
                    raise RuntimeError(f"{method}: {message['error']}")
                return message.get("result", {})

    async def _open(self, socket, url: str) -> None:
        await self._send(socket, "Page.enable")
        await self._send(socket, "Page.navigate", {"url": url})
        # Polling for the flag beats waiting on a lifecycle event: the page is
        # plain server-rendered HTML, so "document is complete" is the whole
        # story, and there is no framework to wait for after it.
        for _ in range(200):
            state = await self._eval(socket, "document.readyState")
            if state == "complete":
                return
            await asyncio.sleep(0.05)
        raise RuntimeError(f"{url} never finished loading")

    async def _eval(self, socket, expression: str):
        result = await self._send(
            socket, "Runtime.evaluate",
            {"expression": expression, "returnByValue": True},
        )
        return result.get("result", {}).get("value")

    async def _centre(self, socket, selector: str) -> tuple[float, float]:
        box = await self._eval(
            socket,
            "(function () {"
            f"  var node = document.querySelector({json.dumps(selector)});"
            "   if (!node) return null;"
            "   var r = node.getBoundingClientRect();"
            "   return [r.left + r.width / 2, r.top + r.height / 2];"
            "})()",
        )
        if not box:
            raise AssertionError(f"nothing matched {selector}")
        return box[0], box[1]

    async def _gesture(self, socket, start, end, *, steps: int = 10) -> None:
        """Press, move in steps, release — as a finger would."""
        async def mouse(kind: str, x: float, y: float) -> None:
            await self._send(socket, "Input.dispatchMouseEvent", {
                "type": kind, "x": x, "y": y,
                "button": "left", "buttons": 1, "clickCount": 1,
            })

        await mouse("mousePressed", *start)
        for step in range(1, steps + 1):
            await mouse(
                "mouseMoved",
                start[0] + (end[0] - start[0]) * step / steps,
                start[1] + (end[1] - start[1]) * step / steps,
            )
            await asyncio.sleep(0.01)
        await mouse("mouseReleased", *end)
        # The gesture ends by submitting a form, so give the navigation a moment.
        await asyncio.sleep(0.6)

    def drag(self, url: str, selector: str, dx: float, dy: float) -> None:
        async def run():
            async with await self._session() as socket:
                await self._open(socket, url)
                start = await self._centre(socket, selector)
                await self._gesture(
                    socket, start, (start[0] + dx, start[1] + dy)
                )

        asyncio.run(run())

    def click(self, url: str, selector: str) -> str:
        """A press and release with no travel at all. Returns where it landed."""
        async def run():
            async with await self._session() as socket:
                await self._open(socket, url)
                at = await self._centre(socket, selector)
                await self._gesture(socket, at, at, steps=1)
                return await self._eval(socket, "location.href")

        return asyncio.run(run())

    def count(self, url: str, selector: str) -> int:
        async def run():
            async with await self._session() as socket:
                await self._open(socket, url)
                return await self._eval(
                    socket,
                    f"document.querySelectorAll({json.dumps(selector)}).length",
                )

        return asyncio.run(run())


@pytest.fixture(scope="module")
def browser():
    driver = Browser()
    yield driver
    driver.close()


@pytest.fixture
def site(tmp_path):
    with Site(tmp_path / "drafts") as running:
        yield running


# --- what a finger can do -----------------------------------------------------


def test_dragging_a_room_onto_another_swaps_them(site, browser):
    draft_id = _four_room_flat(site)
    before = site.json(f"/p/{draft_id}/draft.json")
    assert before["layout_swaps"] == []

    from floorplan_analysis.survey import layout as layout_mod
    from floorplan_analysis.survey.model import SurveyDraft

    plan = layout_mod.build(SurveyDraft.model_validate(before))
    origin = plan.rooms["s01"].centre
    target = next(
        space_id for space_id, rect in plan.rooms.items()
        if space_id != "s01" and rect.centre != origin
    )
    # Drag towards the target room's centre, in screen terms.
    dx = (plan.rooms[target].centre[0] - origin[0])
    dy = (plan.rooms[target].centre[1] - origin[1])
    scale = 40  # the viewBox is in metres; this only has to overshoot the 8px floor
    browser.drag(
        f"{site.base}/p/{draft_id}", '[data-room="s01"] rect', dx * scale, dy * scale
    )

    after = site.json(f"/p/{draft_id}/draft.json")
    assert after["layout_swaps"], "the drag recorded nothing"
    assert after["layout_swaps"][0]["a"] == "s01"


def test_dragging_a_wall_records_a_cut(site, browser):
    draft_id = _four_room_flat(site)
    assert site.json(f"/p/{draft_id}/draft.json")["layout_cuts"] == {}

    browser.drag(f"{site.base}/p/{draft_id}", ".handle", 60, 60)

    cuts = site.json(f"/p/{draft_id}/draft.json")["layout_cuts"]
    assert cuts, "dragging a wall changed nothing"
    fraction = next(iter(cuts.values()))
    assert 0.12 <= fraction <= 0.88


def test_dragging_a_corner_of_the_building_reshapes_it(site, browser):
    """Only meaningful once there is a shape: see the rectangle case below."""
    draft_id = _four_room_flat(site)
    site.post(f"/p/{draft_id}/answer",
              {"group": "shape", "shape": "one_notch",
               "corner": "northeast", "notch_size": "medium"})
    site.json(f"/p/{draft_id}/draft.json")
    url = f"{site.base}/p/{draft_id}"
    browser.count(url, ".corner")  # a load, which pins the arrangement

    from floorplan_analysis.survey import layout as layout_mod
    from floorplan_analysis.survey.model import SurveyDraft

    plan = layout_mod.build(
        SurveyDraft.model_validate(site.json(f"/p/{draft_id}/draft.json"))
    )
    inner = next(
        index for index, (x, y) in enumerate(plan.normalized_outline())
        if 0.01 < x < 0.99 and 0.01 < y < 0.99
    )
    browser.drag(url, f'[data-corner="{inner}"]', -35, 35)

    draft = site.json(f"/p/{draft_id}/draft.json")
    assert draft["layout_outline"], "dragging the corner recorded nothing"
    assert len(draft["layout_outline"]) == 6


def test_a_plain_rectangle_shows_nothing_to_pull(site, browser):
    draft_id = _four_room_flat(site)
    assert browser.count(f"{site.base}/p/{draft_id}", ".corner") == 0


def test_a_tap_is_still_only_a_tap(site, browser):
    """The phase-6 interaction has to survive the phase-8 one.

    Two-sided on purpose. "Nothing changed" alone would pass just as happily if
    the page were blank, so the tap also has to have done its own job: selected
    the room, the way it did before any of this existed.
    """
    draft_id = _four_room_flat(site)
    url = f"{site.base}/p/{draft_id}"
    assert browser.count(url, ".handle") > 0, "the drag layer never rendered"

    landed = browser.click(url, '[data-room="s02"] rect')

    assert landed.endswith("?room=s02"), "a tap stopped selecting the room"
    draft = site.json(f"/p/{draft_id}/draft.json")
    assert draft["layout_swaps"] == []
    assert draft["layout_cuts"] == {}
