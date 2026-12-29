"""Routes for the virtual tour.

Two audiences, and the split is the security model:

  - `/v/<view id>` is public. It serves published tours and nothing else.
  - `/e/<edit id>` is the agent's. As with a survey draft the id is the
    credential, so its pages are never cached, indexed or leaked in a referrer.

Creating tours is open when no token is set, which suits a laptop on the
office network. On the internet, set one (`FPA_TOUR_TOKEN`): without it anybody
who finds the server can fill its disk.
"""

from __future__ import annotations

import hmac
import json
import os
import threading
from pathlib import Path
from typing import Any

from fastapi import APIRouter, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel

from ... import fa
from ...survey.model import SurveyDraft
from ...survey.web.store import DraftStore
from ...schemas import OpeningKind
from .. import checklist, edit, images, photoplan, shape, view
from ..geometry import arrows, landmarks
from ..model import Scene, Tour
from ..plan import snapshot
from ..store import TourStore, view_id_of

HERE = Path(__file__).parent
TEMPLATES = [HERE / "templates", HERE.parents[1] / "survey" / "web" / "templates"]
STATIC = {
    "viewer.js": "text/javascript", "viewer.css": "text/css",
    "editor.js": "text/javascript", "editor.css": "text/css", "shape.js": "text/javascript",
}
ANYWHERE = {"Access-Control-Allow-Origin": "*"}
FOREVER = {"Cache-Control": "public, max-age=31536000, immutable"}
SECRET = {
    "Referrer-Policy": "no-referrer", "X-Robots-Tag": "noindex",
    "Cache-Control": "no-store",
}

# What a door is, in the words an agent uses, most usual first.
KINDS = [
    ("swing_door", "در"), ("cased_opening", "درگاه بی‌در"), ("open_boundary", "باز، بدون دیوار"),
    ("sliding_door", "در کشویی"), ("pocket_door", "در کشویی توی دیوار"),
]
USUAL_ROOMS = [
    "ورودی", "پذیرایی", "نشیمن", "ناهارخوری", "آشپزخانه", "راهرو", "اتاق خواب",
    "اتاق خواب مستر", "اتاق کودک", "حمام", "سرویس بهداشتی", "بالکن", "تراس", "انباری",
]

_GONE = """<!doctype html><html lang="fa" dir="rtl"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>تور پیدا نشد</title>
<body style="font:18px/1.8 system-ui,Tahoma,sans-serif;margin:0;min-height:100vh;display:grid;
place-content:center;text-align:center;padding:24px;background:#17191e;color:#fff">
<h1 style="font-size:24px;margin:0">این تور در دسترس نیست</h1>
<p style="margin:8px 0 0">یا هنوز منتشر نشده یا مشاور آن را برداشته است.</p>"""


def _size(tour: Tour, scene: Scene | None) -> str | None:
    """«۴٫۲ × ۳٫۱ متر، ۱۳ متر مربع», for the room in the photograph."""
    if scene is None or not scene.outline:
        return None
    k = tour.camera_height_m
    lean = shape.axis(scene.outline)
    points = [shape.turn(p, -lean) for p in scene.outline]
    sides = [
        (max(p[i] for p in points) - min(p[i] for p in points)) * k for i in (0, 1)
    ]
    return (
        f"{fa.num(round(max(sides), 1))} × {fa.num(round(min(sides), 1))} متر، "
        f"{fa.num(round(shape.area(points) * k * k, 1))} متر مربع"
    )


class NewTour(BaseModel):
    title: str | None = None
    property_id: str | None = None
    # A survey draft, as `fpa survey` writes it. Without one there is no plan,
    # and the agent places every arrow by hand.
    draft: SurveyDraft | None = None


def create_router(
    tours: TourStore,
    drafts: DraftStore | None = None,
    *,
    token: str | None = None,
    public_url: str | None = None,
) -> APIRouter:
    """The tour routes, to include in any FastAPI application.

    `public_url` is the address buyers reach this at, for the links it hands
    out. Behind a proxy the request alone does not say.
    """
    router = APIRouter()
    templates = Jinja2Templates(directory=[str(t) for t in TEMPLATES])
    templates.env.filters["fa"] = lambda value: fa.to_fa_digits(str(value))
    # One process, one lock: two photographs arriving together would otherwise
    # each load the tour, add themselves, and save it without the other.
    lock = threading.Lock()

    # --- addresses -----------------------------------------------------------

    def prefix(request: Request) -> str:
        return request.scope.get("root_path", "").rstrip("/")

    def absolute(request: Request, path: str) -> str:
        base = public_url or f"{request.url.scheme}://{request.url.netloc}{prefix(request)}"
        return base.rstrip("/") + path

    def view_url(request: Request, tour: Tour) -> str:
        return absolute(request, f"/v/{view_id_of(tour.edit_id)}")

    def summary(request: Request, tour: Tour) -> dict[str, Any]:
        first = tour.start_scene()
        here = view_url(request, tour)
        return {
            "property_id": tour.property_id,
            "title": tour.title,
            "published": tour.published,
            "scenes": len(tour.scenes),
            "view_url": here,
            "json_url": f"{here}/tour.json",
            "cover_url": f"{here}/img/{first.image}-thumb.jpg" if first else None,
            "edit_url": absolute(request, f"/e/{tour.edit_id}"),
        }

    def allowed(given: str | None) -> bool:
        return token is None or hmac.compare_digest((given or "").encode(), token.encode())

    # --- for buyers ----------------------------------------------------------

    def published(view_id: str) -> Tour | None:
        tour = tours.by_view_id(view_id)
        return tour if tour and tour.published and tour.scenes else None

    @router.get("/v/{view_id}", response_class=HTMLResponse)
    def viewer(request: Request, view_id: str):
        tour = published(view_id)
        if tour is None:
            return HTMLResponse(_GONE, status_code=404)
        here, first = view_url(request, tour), tour.start_scene()
        return HTMLResponse(
            view.page(
                tour, lambda name: f"{prefix(request)}/v/{view_id}/img/{name}",
                static=f"{prefix(request)}/tour-static", share=here,
                picture=f"{here}/img/{first.image}-thumb.jpg",
            ),
            # A republished tour should show up on the next visit, not next week.
            headers={"Cache-Control": "no-cache"},
        )

    @router.get("/v/{view_id}/tour.json")
    def viewer_json(request: Request, view_id: str):
        """For `FpaTour.mount` in somebody else's page, hence absolute addresses."""
        tour = published(view_id)
        if tour is None:
            return JSONResponse({"error": "not published"}, 404, headers=ANYWHERE)
        here = view_url(request, tour)
        return JSONResponse(
            view.payload(tour, lambda name: f"{here}/img/{name}"),
            headers={**ANYWHERE, "Cache-Control": "no-cache"},
        )

    def send_image(tour: Tour | None, name: str, headers: dict[str, str]) -> Response:
        path = tours.image(tour, name) if tour else None
        if path is None:
            return Response(status_code=404)
        return FileResponse(path, media_type="image/jpeg", headers=headers)

    @router.get("/v/{view_id}/img/{name}")
    def viewer_image(view_id: str, name: str):
        return send_image(published(view_id), name, {**ANYWHERE, **FOREVER})

    @router.get("/tour-static/{name}")
    def static(name: str):
        if name not in STATIC:
            return Response(status_code=404)
        return FileResponse(
            HERE / "static" / name, media_type=STATIC[name], headers={**ANYWHERE, **FOREVER}
        )

    # --- for the application that owns the listings --------------------------

    def bearer(request: Request) -> str | None:
        scheme, _, value = request.headers.get("authorization", "").partition(" ")
        return value if scheme.lower() == "bearer" else None

    @router.post("/api/tours", status_code=201)
    def api_create(request: Request, body: NewTour):
        if not allowed(bearer(request)):
            raise HTTPException(401, "bad token")
        tour = tours.create(
            title=body.title or "تور مجازی", property_id=body.property_id,
            plan=snapshot(body.draft) if body.draft else None,
        )
        return summary(request, tour)

    @router.get("/api/tours")
    def api_list(request: Request, property_id: str | None = None):
        # Unlike creating, never open: this hands out edit links.
        if token is None:
            raise HTTPException(403, "set FPA_TOUR_TOKEN to list tours")
        if not allowed(bearer(request)):
            raise HTTPException(401, "bad token")
        return [
            summary(request, t) for t in tours.all()
            if property_id is None or t.property_id == property_id
        ]

    # --- starting one by hand ------------------------------------------------

    @router.get("/tours", response_class=HTMLResponse)
    def home(request: Request, problem: str | None = None):
        return templates.TemplateResponse(
            request=request, name="tour_home.html",
            context={"base": prefix(request), "needs_token": token is not None,
                     "problem": problem},
        )

    @router.post("/tours")
    def start(
        request: Request,
        title: str = Form(default=""),
        draft: str = Form(default=""),
        key: str = Form(default=""),
    ):
        if not allowed(key):
            return RedirectResponse(f"{prefix(request)}/tours?problem=key", 303)
        plan = None
        if draft.strip():
            try:
                plan = snapshot(SurveyDraft.model_validate(json.loads(draft)))
            except Exception:  # noqa: BLE001 - a bad paste is a user error
                return RedirectResponse(f"{prefix(request)}/tours?problem=draft", 303)
        tour = tours.create(title=title.strip() or "تور مجازی", plan=plan)
        return RedirectResponse(f"{prefix(request)}/e/{tour.edit_id}", 303)

    # --- the agent's page ----------------------------------------------------

    def editor(
        request: Request, tour: Tour, scene_id: str | None,
        *, yaw: float | None = None, pitch: float | None = None,
        problem: str | None = None, status: int = 200,
    ) -> HTMLResponse:
        base = f"{prefix(request)}/e/{tour.edit_id}"
        scene = tour.scene(scene_id) or tour.start_scene()
        names = tour.names()
        shown = arrows(tour, scene) if scene else []
        here = view_url(request, tour)
        response = templates.TemplateResponse(
            request=request, name="tour_editor.html", status_code=status,
            context={
                "base": base, "static": f"{prefix(request)}/tour-static",
                "version": view.asset_version(),
                "tour": tour, "scene": scene, "names": names, "problem": problem,
                "arrows": shown,
                "hidden": [h for h in scene.hidden_links if tour.scene(h)] if scene else [],
                "linkable": [
                    s for s in tour.scenes
                    if s is not scene and s.id not in {a.to for a in shown}
                ],
                "landmarks": landmarks(tour, scene) if scene else [],
                "gaps": checklist.check(tour),
                "view_url": here,
                "can_refresh": bool(drafts and tour.draft_id),
                "measured": tour.measured,
                "can_shape": bool(scene) and scene.measurable,
                "kinds": KINDS, "usual": USUAL_ROOMS,
                "size": _size(tour, scene),
                "area": photoplan.floor_area(tour.plan) if tour.plan else None,
                # Doors marked from the other side only: one tap finishes each.
                "awaited": [
                    s for s in tour.scenes
                    if scene and any(p.to == scene.id for p in s.passages)
                    and not any(p.to == s.id for p in scene.passages)
                ],
                "pictures": [p for p in tour.pictures if scene and p.scene == scene.id],
                "data": view.script_json({
                    "tour": view.payload(tour, lambda name: f"{base}/img/{name}"),
                    "scene": scene.id if scene else None,
                    "yaw": yaw, "pitch": pitch, "base": base,
                    "shape": {
                        "outline": scene.outline, "ceiling": scene.ceiling,
                        "height": tour.camera_height_m,
                    } if scene and tour.measured and scene.measurable else None,
                }),
            },
        )
        response.headers.update(SECRET)
        return response

    def find(edit_id: str) -> Tour:
        tour = tours.by_edit_id(edit_id)
        if tour is None:
            raise HTTPException(404, "no such tour")
        return tour

    def scene_of(tour: Tour, scene_id: str) -> Scene:
        scene = tour.scene(scene_id)
        if scene is None:
            raise HTTPException(404, "no such scene")
        return scene

    def back(
        request: Request, tour: Tour, scene_id: str | None = None,
        yaw: float | None = None, pitch: float | None = None,
    ) -> RedirectResponse:
        """To the same photograph, still looking the same way."""
        url = f"{prefix(request)}/e/{tour.edit_id}"
        if scene_id:
            url += f"?scene={scene_id}"
            if yaw is not None:
                url += f"&yaw={yaw:.2f}&pitch={pitch or 0:.2f}"
        return RedirectResponse(url, 303)

    @router.get("/e/{edit_id}", response_class=HTMLResponse)
    def edit_page(
        request: Request, edit_id: str, scene: str | None = None,
        yaw: float | None = None, pitch: float | None = None,
    ):
        tour = tours.by_edit_id(edit_id)
        if tour is None:
            return HTMLResponse(_GONE, status_code=404)
        return editor(request, tour, scene, yaw=yaw, pitch=pitch)

    @router.get("/e/{edit_id}/img/{name}")
    def edit_image(edit_id: str, name: str):
        return send_image(
            tours.by_edit_id(edit_id), name,
            {"Cache-Control": "private, max-age=3600", "X-Robots-Tag": "noindex"},
        )

    @router.get("/e/{edit_id}/export.html")
    def export(edit_id: str):
        tour = find(edit_id)
        if not tour.scenes:
            raise HTTPException(409, "nothing to export")
        return HTMLResponse(
            view.export(tour, tours),
            headers={**SECRET, "Content-Disposition": 'attachment; filename="tour.html"'},
        )

    @router.post("/e/{edit_id}/photos")
    def add_photos(
        request: Request, edit_id: str,
        files: list[UploadFile] = File(...),
        room_id: str = Form(default=""), label: str = Form(default=""),
    ):
        tour = find(edit_id)
        problems, scene = [], None
        for file in files:
            try:
                # Outside the lock: this takes seconds, and saving takes none.
                shot = images.ingest(file.file.read(images.MAX_BYTES + 1), tours.images(tour))
            except images.BadPanorama as error:
                problems.append(f"{file.filename}: {error}" if len(files) > 1 else str(error))
                continue
            with lock:
                tour = find(edit_id)
                scene = edit.add_photo(tour, shot, room_id=room_id, label=label.strip())
                tours.save(tour)
        if request.headers.get("x-requested-with") == "fpa":
            return JSONResponse(
                {"scene": scene.id if scene else None, "problems": problems},
                200 if scene else 400,
            )
        if problems:
            return editor(request, tour, scene.id if scene else None,
                          problem=" ".join(problems), status=400)
        return back(request, tour, scene.id if scene else None)

    @router.post("/e/{edit_id}/room")
    def set_room(
        request: Request, edit_id: str, scene: str = Form(...),
        room_id: str = Form(default=""), label: str = Form(default=""),
        same: str | None = Form(default=None),
    ):
        with lock:
            tour = find(edit_id)
            target = scene_of(tour, scene)
            edit.set_room(tour, target, room_id, label.strip()[:60])
            if same is not None:
                edit.set_same_room(tour, target, same or None)
            tours.save(tour)
        return back(request, tour, scene)

    @router.post("/e/{edit_id}/names")
    def set_names(
        request: Request, edit_id: str, scene: str = Form(default=""),
        ids: list[str] = Form(...), labels: list[str] = Form(...),
    ):
        """All of them at once: it is the first thing anybody wants to do, and
        every door afterwards is marked by one of these names."""
        with lock:
            tour = find(edit_id)
            for scene_id, label in zip(ids, labels):
                if target := tour.scene(scene_id):
                    target.label = label.strip()[:60] or None
            photoplan.rebuild(tour)
            tours.save(tour)
        return back(request, tour, scene or None)

    # --- a plan from the photographs -----------------------------------------

    @router.get("/e/{edit_id}/guess")
    def guess(edit_id: str, scene: str):
        """A first drawing of the room's outline, for the agent to correct."""
        tour = find(edit_id)
        target = scene_of(tour, scene)
        if not target.measurable:
            raise HTTPException(409, "not a full sphere")
        path = tours.images(tour) / f"{target.image}-{target.sizes[0]}.jpg"
        found = shape.guess_file(path, ceiling=edit.known_ceiling(tour))
        return JSONResponse(
            {"outline": [[round(v, 4) for v in p] for p in found.outline],
             "ceiling": round(found.ceiling, 4)},
            headers=SECRET,
        )

    @router.post("/e/{edit_id}/shape")
    def set_shape(
        request: Request, edit_id: str, scene: str = Form(...),
        outline: str = Form(default=""), ceiling: float = Form(default=0.8),
        yaw: float = Form(default=0), pitch: float = Form(default=0),
    ):
        try:
            points = [(float(x), float(y)) for x, y in json.loads(outline)] if outline else None
        except (ValueError, TypeError):
            raise HTTPException(400, "bad outline") from None
        with lock:
            tour = find(edit_id)
            if not edit.set_shape(tour, scene_of(tour, scene), points, ceiling):
                return editor(
                    request, tour, scene, yaw=yaw, pitch=pitch, status=400,
                    problem="این شکل اتاق نمی‌شود: باید دور تا دورِ دوربین بسته باشد.",
                )
            tours.save(tour)
        return back(request, tour, scene, yaw, pitch)

    @router.post("/e/{edit_id}/passage")
    def passage(
        request: Request, edit_id: str, scene: str = Form(...),
        to: str = Form(default=""), kind: OpeningKind = Form(default="swing_door"),
        remove: str = Form(default=""),
        yaw: float = Form(default=0), pitch: float = Form(default=0),
    ):
        with lock:
            tour = find(edit_id)
            target = scene_of(tour, scene)
            if remove:
                edit.remove_passage(tour, target, remove)
            else:
                # Finishing the other side's door keeps the kind given to it there.
                there = tour.scene(to)
                kind = next(
                    (p.kind for p in there.passages if p.to == scene), kind
                ) if there and not any(p.to == to for p in target.passages) else kind
                edit.mark_passage(tour, target, to, yaw, kind)
            tours.save(tour)
        return back(request, tour, scene, yaw, pitch)

    @router.post("/e/{edit_id}/window")
    def window(
        request: Request, edit_id: str, scene: str = Form(...), clear: str = Form(default=""),
        yaw: float = Form(default=0), pitch: float = Form(default=0),
    ):
        with lock:
            tour = find(edit_id)
            if clear:
                edit.clear_windows(tour, scene_of(tour, scene))
            else:
                edit.mark_window(tour, scene_of(tour, scene), yaw)
            tours.save(tour)
        return back(request, tour, scene, yaw, pitch)

    # --- ordinary photographs ------------------------------------------------

    @router.post("/e/{edit_id}/pictures")
    def pictures(
        request: Request, edit_id: str, scene: str = Form(...),
        files: list[UploadFile] = File(default=[]), remove: str = Form(default=""),
    ):
        problems, added = [], False
        if remove:
            with lock:
                tour = find(edit_id)
                gone = edit.remove_picture(tour, remove)
                tours.save(tour)
                if gone:
                    tours.forget_image(tour, gone)
        for file in files:
            tour = find(edit_id)
            scene_of(tour, scene)
            try:
                shot = images.ingest_picture(
                    file.file.read(images.MAX_BYTES + 1), tours.images(tour))
            except images.BadPanorama as error:
                problems.append(f"{file.filename}: {error}" if len(files) > 1 else str(error))
                continue
            with lock:
                tour = find(edit_id)
                edit.add_picture(tour, scene_of(tour, scene), shot)
                tours.save(tour)
                added = True
        if request.headers.get("x-requested-with") == "fpa":
            return JSONResponse(
                {"scene": scene if added else None, "problems": problems}, 200 if added else 400)
        if problems:
            return editor(request, find(edit_id), scene, problem=" ".join(problems), status=400)
        return back(request, find(edit_id), scene)

    @router.post("/e/{edit_id}/align")
    def align(
        request: Request, edit_id: str, scene: str = Form(...),
        landmark: str = Form(...), yaw: float = Form(...), pitch: float = Form(default=0),
    ):
        with lock:
            tour = find(edit_id)
            if edit.align(tour, scene_of(tour, scene), landmark, yaw):
                tours.save(tour)
        return back(request, tour, scene, yaw, pitch)

    @router.post("/e/{edit_id}/move")
    def move(
        request: Request, edit_id: str, scene: str = Form(...),
        x: float = Form(...), y: float = Form(...),
        yaw: float = Form(default=0), pitch: float = Form(default=0),
    ):
        with lock:
            tour = find(edit_id)
            edit.move(tour, scene_of(tour, scene), x, y)
            tours.save(tour)
        return back(request, tour, scene, yaw, pitch)

    @router.post("/e/{edit_id}/start-view")
    def start_view(
        request: Request, edit_id: str, scene: str = Form(...),
        yaw: float = Form(...), pitch: float = Form(default=0), first: str = Form(default=""),
    ):
        with lock:
            tour = find(edit_id)
            edit.set_start_view(scene_of(tour, scene), tours.images(tour), yaw, pitch)
            if first:
                tour.start = scene
            tours.save(tour)
        return back(request, tour, scene, yaw, pitch)

    @router.post("/e/{edit_id}/link")
    def link(
        request: Request, edit_id: str, scene: str = Form(...), to: str = Form(...),
        yaw: float = Form(...), pitch: float = Form(...),
    ):
        with lock:
            tour = find(edit_id)
            if edit.place_link(tour, scene_of(tour, scene), to, yaw, pitch):
                tours.save(tour)
        return back(request, tour, scene, yaw, pitch)

    @router.post("/e/{edit_id}/unlink")
    def unlink(
        request: Request, edit_id: str, scene: str = Form(...), to: str = Form(...),
        restore: str = Form(default=""),
        yaw: float = Form(default=0), pitch: float = Form(default=0),
    ):
        with lock:
            tour = find(edit_id)
            (edit.restore_link if restore else edit.remove_link)(scene_of(tour, scene), to)
            tours.save(tour)
        return back(request, tour, scene, yaw, pitch)

    @router.post("/e/{edit_id}/info")
    def info(
        request: Request, edit_id: str, scene: str = Form(...),
        title: str = Form(default=""), text: str = Form(default=""), remove: str = Form(default=""),
        yaw: float = Form(default=0), pitch: float = Form(default=0),
    ):
        with lock:
            tour = find(edit_id)
            target = scene_of(tour, scene)
            if remove:
                edit.remove_info(target, remove)
            elif title.strip():
                edit.add_info(target, title.strip()[:80], text.strip()[:400], yaw, pitch)
            tours.save(tour)
        return back(request, tour, scene, yaw, pitch)

    @router.post("/e/{edit_id}/sweep")
    def sweep(request: Request, edit_id: str, scene: str = Form(...), hfov: float = Form(...)):
        with lock:
            tour = find(edit_id)
            target = scene_of(tour, scene)
            was = target.image
            edit.resweep(target, tours.images(tour), hfov)
            tours.save(tour)
            tours.forget_image(tour, was)
        return back(request, tour, scene)

    @router.post("/e/{edit_id}/order")
    def order(request: Request, edit_id: str, scene: str = Form(...), step: int = Form(...)):
        with lock:
            tour = find(edit_id)
            edit.reorder(tour, scene_of(tour, scene), 1 if step > 0 else -1)
            tours.save(tour)
        return back(request, tour, scene)

    @router.post("/e/{edit_id}/remove")
    def remove(request: Request, edit_id: str, scene: str = Form(...)):
        with lock:
            tour = find(edit_id)
            target = scene_of(tour, scene)
            own = {p.image for p in tour.pictures if p.scene == target.id}
            edit.remove_scene(tour, target)
            tours.save(tour)
            for key in {target.image, *own}:
                tours.forget_image(tour, key)
        return back(request, tour)

    @router.post("/e/{edit_id}/settings")
    def settings(
        request: Request, edit_id: str,
        title: str = Form(default=""), scene: str = Form(default=""),
        height_cm: float | None = Form(default=None),
    ):
        with lock:
            tour = find(edit_id)
            tour.title = title.strip()[:120] or tour.title
            if height_cm is not None:
                edit.set_camera_height(tour, height_cm / 100)
            tours.save(tour)
        return back(request, tour, scene or None)

    @router.post("/e/{edit_id}/publish")
    def publish(
        request: Request, edit_id: str,
        on: str = Form(default=""), scene: str = Form(default=""),
    ):
        with lock:
            tour = find(edit_id)
            tour.published = bool(on) and bool(tour.scenes)
            tours.save(tour)
        return back(request, tour, scene or None)

    @router.post("/e/{edit_id}/plan")
    def refresh(request: Request, edit_id: str):
        with lock:
            tour = find(edit_id)
            draft = drafts.load(tour.draft_id) if drafts and tour.draft_id else None
            if draft is not None:
                edit.refresh_plan(tour, draft)
                tours.save(tour)
        return back(request, tour)

    return router


def create_app(
    root: Path | str = ".fpa-tours",
    drafts: Path | str | None = None,
    *,
    token: str | None = None,
    public_url: str | None = None,
) -> FastAPI:
    """Tours on their own. This is the one to put on the internet.

    The survey's app also includes these routes, but everything else it serves
    is open to whoever can reach it.
    """
    app = FastAPI(title="تور مجازی", docs_url=None, redoc_url=None)
    app.include_router(create_router(
        TourStore(root), DraftStore(drafts) if drafts else None,
        token=token or os.environ.get("FPA_TOUR_TOKEN") or None,
        public_url=public_url or os.environ.get("FPA_TOUR_URL") or None,
    ))

    @app.get("/", include_in_schema=False)
    def root_page(request: Request):
        return RedirectResponse(f"{request.scope.get('root_path', '')}/tours", 303)

    return app
