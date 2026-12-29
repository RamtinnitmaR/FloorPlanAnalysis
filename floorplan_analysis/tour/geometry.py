"""Where things are, seen from where the camera stood.

Pure functions over a `Tour`. The one with consequences is `arrows`: it turns
"this photograph was taken in the hall, facing the bedroom door" into every
arrow the hall should have.
"""

from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass
from typing import Literal

from .. import fa
from .model import PlanDoor, Scene, Tour, TourPlan

# How high the lens sat. Only decides how far down an arrow lies on the floor,
# so an agent who held it at 1.3 m will not notice.
CAMERA_HEIGHT_M = 1.5

# An arrow at the end of a long corridor would otherwise sit on the horizon. One
# in a doorway an arm's length away would be at the buyer's feet, off the bottom
# of a wide screen and under the strip of rooms on a phone; held up here it reads
# as lying on the floor just beyond the door, which is where they are going.
PITCH_RANGE = (-26.0, -9.0)

# A door whose distance nobody knows.
MARKED_PITCH = -16.0

# Two rooms through the same doorway land on the same spot. Pushed this far
# apart, their labels can both be read and both be hit with a thumb.
MIN_SEPARATION_DEG = 18.0


def wrap(degrees: float) -> float:
    """To (-180, 180]."""
    wrapped = math.fmod(degrees, 360.0)
    if wrapped > 180.0:
        wrapped -= 360.0
    elif wrapped <= -180.0:
        wrapped += 360.0
    return wrapped


def bearing(from_xy: tuple[float, float], to_xy: tuple[float, float]) -> float:
    """Clockwise from the top of the sheet. The sheet's y runs *down*."""
    dx, dy = to_xy[0] - from_xy[0], to_xy[1] - from_xy[1]
    return math.degrees(math.atan2(dx, -dy))


def floor_pitch(distance_m: float) -> float:
    pitch = -math.degrees(math.atan2(CAMERA_HEIGHT_M, max(distance_m, 0.1)))
    return min(max(pitch, PITCH_RANGE[0]), PITCH_RANGE[1])


def position(tour: Tour, scene: Scene) -> tuple[float, float] | None:
    """Where the camera stood, in plan metres. None when nothing says."""
    if scene.x is not None and scene.y is not None:
        return scene.x, scene.y
    room = tour.plan.room(scene.room_id) if tour.plan else None
    if room is None:
        return None
    # Several in one room are spread along its long side, which is why anyone
    # takes more than one.
    siblings = [s for s in tour.scenes if s.room_id == scene.room_id]
    share = (siblings.index(scene) + 0.5) / len(siblings)
    width, height = room.x1 - room.x0, room.y1 - room.y0
    if width >= height:
        return room.x0 + width * share, (room.y0 + room.y1) / 2
    return (room.x0 + room.x1) / 2, room.y0 + height * share


# --- alignment ---------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Landmark:
    """Something visible in the photograph whose bearing the plan knows."""

    id: str
    label: str
    bearing: float


def landmarks(tour: Tour, scene: Scene) -> list[Landmark]:
    here = position(tour, scene)
    if here is None or tour.plan is None:
        return []
    out: list[Landmark] = []
    for index, door in enumerate(tour.plan.doors):
        if scene.room_id not in (door.a, door.b):
            continue
        other = tour.plan.room(door.b if door.a == scene.room_id else door.a)
        what = {"open_boundary": "سمتِ", "cased_opening": "درگاهِ"}.get(door.kind, "درِ")
        out.append(Landmark(f"d{index}", f"{what} {other.name}", bearing(here, (door.x, door.y))))
    for index, window in enumerate(tour.plan.windows):
        if window.room == scene.room_id:
            out.append(
                Landmark(f"w{index}", f"پنجره‌ی رو به {fa.WALL[window.wall]}",
                         bearing(here, (window.x, window.y)))
            )
    # Two windows in one wall cannot be told apart by name.
    labels = [landmark.label for landmark in out]
    return [
        landmark if labels.count(landmark.label) == 1 else Landmark(
            landmark.id,
            f"{landmark.label} ({fa.num(labels[:i + 1].count(landmark.label))})",
            landmark.bearing,
        )
        for i, landmark in enumerate(out)
    ]


def heading_from(landmark_bearing: float, yaw: float) -> float:
    """The photograph's heading, given that `yaw` in it shows the landmark."""
    return wrap(landmark_bearing - yaw)


# --- arrows ------------------------------------------------------------------


@dataclass(slots=True)
class Arrow:
    to: str
    yaw: float
    pitch: float
    source: Literal["plan", "hand"]


def _reachable_through(
    plan: TourPlan, room_id: str, photographed: set[str]
) -> list[tuple[PlanDoor, PlanDoor, str]]:
    """(first door, last door, room) for each next room that has a photograph.

    Walks *through* rooms nobody photographed. A flat where the agent skipped
    the hall is still a flat where the bedroom is reached by the hall's door,
    and without this the tour would fall apart into islands.
    """
    out = []
    seen = {room_id}
    queue: deque[tuple[str, PlanDoor | None]] = deque([(room_id, None)])
    while queue:
        current, first = queue.popleft()
        for door in plan.doors:
            if current not in (door.a, door.b):
                continue
            other = door.b if door.a == current else door.a
            if other in seen:
                continue
            seen.add(other)
            if other in photographed:
                out.append((first or door, door, other))
            else:
                queue.append((other, first or door))
    return out


def _spread(arrows: list[Arrow]) -> None:
    """Push apart arrows that landed on top of each other, in place."""
    arrows.sort(key=lambda a: a.yaw)
    for _ in range(6):
        moved = False
        for index, left in enumerate(arrows):
            right = arrows[(index + 1) % len(arrows)]
            if right is left:
                return
            # The last and the first are neighbours too, across the back.
            gap = (right.yaw - left.yaw) % 360.0
            overlap = MIN_SEPARATION_DEG - gap
            if overlap > 1e-6:
                left.yaw = wrap(left.yaw - overlap / 2)
                right.yaw = wrap(right.yaw + overlap / 2)
                moved = True
        if not moved:
            return


def arrows(tour: Tour, scene: Scene) -> list[Arrow]:
    """Every arrow in this photograph: by hand where given, else from the plan."""
    by_hand = [
        Arrow(link.to, link.yaw, link.pitch, "hand")
        for link in scene.links if tour.scene(link.to)
    ]
    here = position(tour, scene)
    settled = {a.to for a in by_hand} | set(scene.hidden_links) | {scene.id}
    if tour.plan is None or here is None or scene.heading is None:
        # Not on a plan, but somebody said where its doors are, and that is
        # all an arrow needs. It is also all a phone's panorama can ever have.
        marked = [
            Arrow(p.to, p.yaw, MARKED_PITCH, "plan")
            for p in scene.passages if tour.scene(p.to) and p.to not in settled
        ]
        _spread(marked)
        return by_hand + marked

    derived: list[Arrow] = []

    def add(target: Scene, towards: tuple[float, float]) -> None:
        if target.id in settled:
            return
        settled.add(target.id)
        derived.append(
            Arrow(
                target.id,
                wrap(bearing(here, towards) - scene.heading),
                floor_pitch(math.dist(here, towards)),
                "plan",
            )
        )

    for sibling in tour.scenes:
        if scene.room_id and sibling.room_id == scene.room_id and sibling is not scene:
            add(sibling, position(tour, sibling))

    photographed = {s.room_id for s in tour.scenes if s.room_id}
    for first, last, room_id in _reachable_through(tour.plan, scene.room_id, photographed):
        target = min(
            (s for s in tour.scenes if s.room_id == room_id),
            key=lambda s: math.dist(position(tour, s), (last.x, last.y)),
        )
        # Where there is no wall there is no doorway to aim at, and the middle
        # of a six-metre opening is nowhere in particular. Point at the spot.
        open_plan = first is last and first.kind == "open_boundary"
        add(target, position(tour, target) if open_plan else (first.x, first.y))

    # Doors marked in this photograph and not yet in the one beyond. The plan
    # cannot place that room, and a buyer can walk into it all the same.
    known = {tour.scene(a.to).room_id for a in derived} - {None}
    for passage in scene.passages:
        beyond = tour.scene(passage.to)
        if beyond and beyond.id not in settled and beyond.room_id not in known:
            settled.add(beyond.id)
            derived.append(Arrow(beyond.id, passage.yaw, MARKED_PITCH, "plan"))

    _spread(derived)
    return by_hand + derived


def arrival(tour: Tour, scene: Scene, to: str) -> float | None:
    """Which way to face on coming out of a door that was marked on both sides.

    Only needed off the plan: on it, the two headings say the same thing.
    """
    there = tour.scene(to)
    back = next((p for p in there.passages if p.to == scene.id), None) if there else None
    if back is None or (scene.heading is not None and there.heading is not None):
        return None
    return wrap(back.yaw + 180.0)


def unreachable(tour: Tour) -> list[Scene]:
    """Photographs no sequence of arrows gets to from the first one."""
    start = tour.start_scene()
    if start is None:
        return []
    seen, queue = {start.id}, deque([start])
    while queue:
        for arrow in arrows(tour, queue.popleft()):
            if arrow.to not in seen:
                seen.add(arrow.to)
                queue.append(tour.scene(arrow.to))
    return [s for s in tour.scenes if s.id not in seen]
