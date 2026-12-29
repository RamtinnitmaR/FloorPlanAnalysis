"""Everything an agent can do to a tour, one function each.

Plain functions over a `Tour`, for the reason `survey/questions.py` is: the page
is one front end, and a host application with its own is entitled to exactly the
same behaviour. None of them save; the caller does, once, when it is happy.
"""

from __future__ import annotations

import math
import secrets
from pathlib import Path

from ..survey.model import SurveyDraft
from ..schemas import OpeningKind
from . import images, photoplan, shape
from .geometry import heading_from, landmarks, wrap
from .model import InfoPoint, Link, Passage, Picture, Scene, Tour
from .plan import snapshot

# A 360° camera is held at chest height or on a stand. Outside this it was typed
# in the wrong unit.
CAMERA_HEIGHTS_M = (0.5, 2.6)


def _pitch(value: float) -> float:
    return max(-90.0, min(90.0, value))


def _apply(scene: Scene, shot: images.Panorama) -> None:
    scene.image, scene.sizes, scene.sweep = shot.key, shot.sizes, shot.sweep
    scene.hfov, scene.pitch_min, scene.pitch_max = shot.hfov, shot.pitch_min, shot.pitch_max


def add_photo(
    tour: Tour, shot: images.Panorama, *, room_id: str | None = None, label: str | None = None
) -> Scene:
    known = tour.plan.room(room_id) if tour.plan else None
    scene = Scene(
        id=tour.next_scene_id(), room_id=known.id if known else None,
        label=label or None, image=shot.key, sizes=shot.sizes,
    )
    _apply(scene, shot)
    # The camera's own compass is only worth anything when the plan's top is
    # known to be north. Good to a few degrees outdoors and worse beside a
    # fridge, so it saves the agent a step rather than settling the matter.
    if shot.compass is not None and tour.plan and tour.plan.north_known:
        scene.heading = wrap(shot.compass)
    tour.scenes.append(scene)
    return scene


def resweep(scene: Scene, folder: Path, hfov: float) -> None:
    """Correct how far a phone sweep turned, from the copy that was kept."""
    source = folder / f"{scene.image}-source.jpg"
    if scene.sweep and source.is_file():
        _apply(scene, images.ingest(source.read_bytes(), folder, sweep_hfov=hfov))


def set_room(tour: Tour, scene: Scene, room_id: str | None, label: str | None = None) -> None:
    if tour.measured:
        # Rooms are made of photographs here; there is only the name to give.
        scene.label = label or None
        photoplan.rebuild(tour)
        return
    room = tour.plan.room(room_id) if tour.plan else None
    new_id = room.id if room else None
    if new_id != scene.room_id:
        # Both were statements about the room it is no longer in.
        scene.heading = scene.x = scene.y = None
    scene.room_id = new_id
    scene.label = label or None


# --- a plan from the photographs ---------------------------------------------


def set_shape(
    tour: Tour, scene: Scene, outline: list[tuple[float, float]] | None, ceiling: float | None
) -> bool:
    """The room's outline, as agreed with the agent. None forgets it."""
    if outline is None:
        scene.outline = scene.ceiling = None
    else:
        points = shape.squared([(float(x), float(y)) for x, y in outline])
        if not (3 <= len(points) <= 40) or not all(
            math.isfinite(v) and abs(v) < 40 for p in points for v in p
        ) or shape.area(points) < 0.1 or not shape.contains(points, (0.0, 0.0)):
            return False
        scene.outline = [(round(x, 4), round(y, 4)) for x, y in points]
        scene.ceiling = min(max(ceiling or 0.8, 0.2), 6.0)
    photoplan.rebuild(tour)
    return True


def known_ceiling(tour: Tour) -> float | None:
    """The ceiling the agent settled on in the rooms done so far."""
    heights = sorted(s.ceiling for s in tour.scenes if s.outline and s.ceiling)
    return heights[len(heights) // 2] if heights else None


def mark_passage(tour: Tour, scene: Scene, to: str, yaw: float, kind: OpeningKind) -> bool:
    """`yaw` in this photograph is the middle of the door to `to`."""
    if to == scene.id or tour.scene(to) is None:
        return False
    scene.passages = [p for p in scene.passages if p.to != to]
    scene.passages.append(Passage(id=secrets.token_hex(4), to=to, yaw=wrap(yaw), kind=kind))
    # Both sides are the same hole in the wall, and the last word on what kind.
    for back in tour.scene(to).passages:
        if back.to == scene.id:
            back.kind = kind
    restore_link(scene, to)
    photoplan.rebuild(tour)
    return True


def remove_passage(tour: Tour, scene: Scene, passage_id: str) -> None:
    scene.passages = [p for p in scene.passages if p.id != passage_id]
    photoplan.rebuild(tour)


def mark_window(tour: Tour, scene: Scene, yaw: float) -> None:
    if len(scene.windows) < 30:
        scene.windows.append(round(wrap(yaw), 2))
    photoplan.rebuild(tour)


def clear_windows(tour: Tour, scene: Scene) -> None:
    scene.windows = []
    photoplan.rebuild(tour)


def set_same_room(tour: Tour, scene: Scene, other: str | None) -> None:
    """Say this is a second photograph of the room `other` was taken in."""
    main = tour.scene(other)
    if main is not None and main.same_room:
        main = tour.scene(main.same_room)
    scene.same_room = main.id if main and main is not scene else None
    if scene.same_room:
        # Whatever was hanging on this one now hangs on the one it hangs on.
        for third in tour.scenes:
            if third.same_room == scene.id:
                third.same_room = scene.same_room
    photoplan.rebuild(tour)


def set_camera_height(tour: Tour, metres: float) -> None:
    tour.camera_height_m = min(max(metres, CAMERA_HEIGHTS_M[0]), CAMERA_HEIGHTS_M[1])
    photoplan.rebuild(tour)


# --- ordinary photographs ----------------------------------------------------


def add_picture(tour: Tour, scene: Scene, shot: tuple[str, int, int]) -> Picture:
    key, width, height = shot
    picture = Picture(
        id=secrets.token_hex(4), scene=scene.id, image=key, width=width, height=height
    )
    tour.pictures.append(picture)
    return picture


def remove_picture(tour: Tour, picture_id: str) -> str | None:
    """Out of the tour. Returns its image, for the store to forget."""
    gone = next((p for p in tour.pictures if p.id == picture_id), None)
    if gone:
        tour.pictures.remove(gone)
    return gone.image if gone else None


# --- a surveyed plan ---------------------------------------------------------


def align(tour: Tour, scene: Scene, landmark_id: str, yaw: float) -> bool:
    """The agent is looking at `landmark_id`, at `yaw` in the photograph."""
    seen = next((m for m in landmarks(tour, scene) if m.id == landmark_id), None)
    if seen is None:
        return False
    scene.heading = heading_from(seen.bearing, yaw)
    return True


def move(tour: Tour, scene: Scene, x: float, y: float) -> None:
    """Where the camera stood. Kept inside its room, clear of the walls."""
    room = tour.plan.room(scene.room_id) if tour.plan else None
    if room is None or tour.measured:
        return  # a measured plan knows where the camera was
    gap = min(0.2, (room.x1 - room.x0) / 4, (room.y1 - room.y0) / 4)
    scene.x = min(max(x, room.x0 + gap), room.x1 - gap)
    scene.y = min(max(y, room.y0 + gap), room.y1 - gap)


def set_start_view(scene: Scene, folder: Path, yaw: float, pitch: float) -> None:
    scene.start_yaw, scene.start_pitch = wrap(yaw), _pitch(pitch)
    images.rethumb(folder, scene.image, scene.start_yaw)


def place_link(tour: Tour, scene: Scene, to: str, yaw: float, pitch: float) -> bool:
    if to == scene.id or tour.scene(to) is None:
        return False
    scene.links = [link for link in scene.links if link.to != to]
    scene.links.append(Link(to=to, yaw=wrap(yaw), pitch=_pitch(pitch)))
    scene.hidden_links = [h for h in scene.hidden_links if h != to]
    return True


def remove_link(scene: Scene, to: str) -> None:
    """Take an arrow out, wherever it came from.

    Removing a hand-placed one also hides the plan's: otherwise the arrow would
    jump to where the plan thinks it goes, which is not what "remove" means.
    """
    scene.links = [link for link in scene.links if link.to != to]
    if to not in scene.hidden_links:
        scene.hidden_links.append(to)


def restore_link(scene: Scene, to: str) -> None:
    """Back to whatever the plan says."""
    scene.links = [link for link in scene.links if link.to != to]
    scene.hidden_links = [h for h in scene.hidden_links if h != to]


def add_info(scene: Scene, title: str, text: str | None, yaw: float, pitch: float) -> None:
    scene.info.append(InfoPoint(
        id=secrets.token_hex(4), title=title, text=text or None,
        yaw=wrap(yaw), pitch=_pitch(pitch),
    ))


def remove_info(scene: Scene, info_id: str) -> None:
    scene.info = [i for i in scene.info if i.id != info_id]


def reorder(tour: Tour, scene: Scene, step: int) -> None:
    here = tour.scenes.index(scene)
    there = max(0, min(len(tour.scenes) - 1, here + step))
    tour.scenes.insert(there, tour.scenes.pop(here))


def remove_scene(tour: Tour, scene: Scene) -> None:
    tour.scenes.remove(scene)
    for other in tour.scenes:
        other.links = [link for link in other.links if link.to != scene.id]
        other.hidden_links = [h for h in other.hidden_links if h != scene.id]
        other.passages = [p for p in other.passages if p.to != scene.id]
        if other.same_room == scene.id:
            other.same_room = None
    tour.pictures = [p for p in tour.pictures if p.scene != scene.id]
    if tour.start == scene.id:
        tour.start = None
    photoplan.rebuild(tour)


def refresh_plan(tour: Tour, draft: SurveyDraft) -> None:
    """Take the survey as it is now. Photographs of rooms it lost come loose."""
    tour.plan = snapshot(draft)
    for scene in tour.scenes:
        room = tour.plan.room(scene.room_id) if tour.plan else None
        if room is None:
            scene.room_id = scene.heading = scene.x = scene.y = None
        elif scene.x is not None:
            move(tour, scene, scene.x, scene.y)
