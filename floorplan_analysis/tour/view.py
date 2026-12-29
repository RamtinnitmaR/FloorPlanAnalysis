"""What a viewer is sent. No web framework here, so any host can serve it.

`payload` is assembled field by field on purpose. The tour document holds the
secret edit id, and a public response built by leaving things *out* of it would
leak whatever is added next.
"""

from __future__ import annotations

import base64
import hashlib
import html
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .geometry import arrival, arrows, position
from .model import PICTURE_WIDTH, Scene, Tour
from .photoplan import floor_area
from .store import TourStore

STATIC = Path(__file__).parent / "web" / "static"

# Big enough to look sharp on a phone and small enough that a whole flat still
# travels as one message attachment.
EXPORT_MAX_WIDTH = 4096


def _scene(tour: Tour, scene: Scene, name: str, url: Callable[[str], str]) -> dict[str, Any]:
    room = tour.plan.room(scene.room_id) if tour.plan else None
    here = position(tour, scene)
    return {
        "id": scene.id,
        "name": name,
        "room": room.id if room else None,
        "area": room.area_sqm if room else None,
        "x": round(here[0], 3) if here else None,
        "y": round(here[1], 3) if here else None,
        "heading": scene.heading if here else None,
        "start": [scene.start_yaw, scene.start_pitch],
        "hfov": scene.hfov,
        "pitch": [scene.pitch_min, scene.pitch_max],
        "images": {str(w): url(f"{scene.image}-{w}.jpg") for w in scene.sizes},
        "thumb": url(f"{scene.image}-thumb.jpg"),
        "links": [
            {"to": a.to, "yaw": round(a.yaw, 2), "pitch": round(a.pitch, 2),
             "hand": a.source == "hand", "arrive": arrival(tour, scene, a.to)}
            for a in arrows(tour, scene)
        ],
        "info": [
            {"yaw": i.yaw, "pitch": i.pitch, "title": i.title, "text": i.text}
            for i in scene.info
        ],
    }


def payload(tour: Tour, url: Callable[[str], str]) -> dict[str, Any]:
    """Everything the viewer needs. `url` turns an image name into its address."""
    names = tour.names()
    start = tour.start_scene()
    return {
        "title": tour.title,
        "start": start.id if start else None,
        "plan": {
            "svg": tour.plan.svg,
            # Only a plan measured from the photographs has an area of its own.
            # A surveyed one repeats what somebody typed in.
            "area": floor_area(tour.plan) if tour.plan.source == "photos" else None,
        } if tour.plan else None,
        "scenes": [_scene(tour, s, names[s.id], url) for s in tour.scenes],
        "pictures": [
            {"id": p.id, "scene": p.scene, "url": url(f"{p.image}-{PICTURE_WIDTH}.jpg"),
             "thumb": url(f"{p.image}-thumb.jpg"), "w": p.width, "h": p.height}
            # In the order the rooms are, whatever order they were uploaded in.
            for s in tour.scenes for p in tour.pictures if p.scene == s.id
        ],
    }


def script_json(data: Any) -> str:
    """JSON that is safe between `<script>` tags, whatever a title contains."""
    return (
        json.dumps(data, ensure_ascii=False, separators=(",", ":"))
        .replace("&", "\\u0026").replace("<", "\\u003c").replace(">", "\\u003e")
        .replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")
    )


def asset_version() -> str:
    """Changes when the viewer does, so a cached copy never outlives it."""
    digest = hashlib.sha256()
    for path in sorted(STATIC.iterdir()):
        digest.update(path.read_bytes())
    return digest.hexdigest()[:10]


_PAGE = """<!doctype html>
<html lang="fa" dir="rtl">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<title>{title}</title>
{head}
<style>html, body {{ margin: 0; height: 100%; background: #17191e; }} #tour {{ height: 100vh; height: 100dvh; }}</style>
</head>
<body>
<div id="tour"></div>
<script type="application/json" id="data">{data}</script>
{script}
<script>
window.fpaTour = FpaTour.mount(document.getElementById('tour'), JSON.parse(document.getElementById('data').textContent),
  {{ hash: true, scene: location.hash.slice(1), share: {share} }});
</script>
</body>
</html>
"""


def page(
    tour: Tour, url: Callable[[str], str], *, static: str, share: str, picture: str | None
) -> str:
    """The public page. `share` is its own absolute address."""
    title = html.escape(tour.title)
    version = asset_version()
    # What Telegram and WhatsApp show when the link is pasted into a chat, which
    # is how nearly every tour is going to arrive.
    head = (
        f'<meta property="og:title" content="{title}">\n'
        '<meta property="og:description" content="تور مجازی ۳۶۰ درجه. اتاق به اتاق ببینید.">\n'
        f'<meta property="og:url" content="{html.escape(share)}">\n'
        + (f'<meta property="og:image" content="{html.escape(picture)}">\n' if picture else "")
        + f'<link rel="stylesheet" href="{static}/viewer.css?v={version}">'
    )
    return _PAGE.format(
        title=title, head=head, data=script_json(payload(tour, url)),
        script=f'<script src="{static}/viewer.js?v={version}"></script>',
        share=script_json(share),
    )


def export(tour: Tour, store: TourStore, *, head: str = "") -> str:
    """The whole tour as one HTML file, photographs and all.

    For handing over on a memory stick, or putting on a site that can host a
    file and nothing else. It loads nothing from anywhere.
    """
    small = tour.model_copy(deep=True)
    for scene in small.scenes:
        usable = [w for w in scene.sizes if w <= EXPORT_MAX_WIDTH]
        # The first for something to show at once, the last for looking at.
        scene.sizes = sorted({usable[0], usable[-1]}) if usable else scene.sizes[:1]

    def data_url(name: str) -> str:
        raw = (store.images(tour) / name).read_bytes()
        return "data:image/jpeg;base64," + base64.b64encode(raw).decode()

    return _PAGE.format(
        title=html.escape(tour.title),
        head=f"{head}<style>{(STATIC / 'viewer.css').read_text(encoding='utf-8')}</style>",
        data=script_json(payload(small, data_url)),
        script=f"<script>{(STATIC / 'viewer.js').read_text(encoding='utf-8')}</script>",
        share="null",
    )
