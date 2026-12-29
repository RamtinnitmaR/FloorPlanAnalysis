"""Everything an agent can do to a tour, one function each.

Plain functions over a `Tour`, for the reason `survey/questions.py` is: the page
is one front end, and a host application with its own is entitled to exactly the
same behaviour. None of them save; the caller does, once, when it is happy.
"""

from __future__ import annotations

import secrets
from pathlib import Path

from ..survey.model import SurveyDraft
from . import images
from .geometry import heading_from, landmarks, wrap
from .model import InfoPoint, Link, Scene, Tour
from .plan import snapshot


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
    room = tour.plan.room(room_id) if tour.plan else None
    new_id = room.id if room else None
    if new_id != scene.room_id:
        # Both were statements about the room it is no longer in.
        scene.heading = scene.x = scene.y = None
    scene.room_id = new_id
    scene.label = label or None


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
    if room is None:
        return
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
    if tour.start == scene.id:
        tour.start = None


def refresh_plan(tour: Tour, draft: SurveyDraft) -> None:
    """Take the survey as it is now. Photographs of rooms it lost come loose."""
    tour.plan = snapshot(draft)
    for scene in tour.scenes:
        room = tour.plan.room(scene.room_id) if tour.plan else None
        if room is None:
            scene.room_id = scene.heading = scene.x = scene.y = None
        elif scene.x is not None:
            move(tour, scene, scene.x, scene.y)
