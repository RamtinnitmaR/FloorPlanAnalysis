"""The floor plan of a flat, from nothing but its photographs.

Each photograph gives one room, measured but adrift: its outline is known around
its own lens and nothing says where that lens stood. A door joins two of them.
Seen from both sides it is the same hole in the same wall, so the second room
turns until its wall faces the first one's and slides until the doors meet. Start
from one room, go through every door, and the flat assembles itself.

A circle of rooms closes with a gap of some centimetres, because every tap was a
degree off somewhere. `_close` shares that out between the walls rather than
leaving it all in whichever door happened to be last.
"""

from __future__ import annotations

import math
from collections import Counter, deque
from dataclasses import dataclass, field
from html import escape

from .. import fa
from . import shape
from .model import Passage, PlanDoor, PlanRoom, PlanWindow, Scene, Tour, TourPlan
from .shape import Point

WALL_M = 0.12
# Leaves drawn at the width doors usually are. The photograph could say, for two
# more taps a door, and nobody buys a flat for the width of its doors.
_LEAF = {"swing_door": 0.85, "exterior_door": 0.95, "cased_opening": 1.1,
         "sliding_door": 1.6, "pocket_door": 0.85}
_WINDOW_M = 1.4
_PADDING = 0.45

OUTDOORS = {"balcony", "terrace", "porch"}


@dataclass(slots=True)
class Problem:
    """Something the photographs disagree about, and which one to look at."""

    kind: str  # one_sided | which_way | overlap | crooked
    scene: str
    other: str


@dataclass(slots=True)
class _Pose:
    """A photograph on the plan: where the lens stood and what it faced."""

    x: float
    y: float
    heading: float

    def place(self, point: Point) -> Point:
        x, y = shape.turn(point, self.heading)
        return x + self.x, y + self.y


@dataclass(slots=True)
class Assembly:
    poses: dict[str, _Pose] = field(default_factory=dict)
    # Room outlines on the plan, by the photograph that shaped each.
    rooms: dict[str, list[Point]] = field(default_factory=dict)
    # (photograph, its mark, the photograph on the other side, that one's mark)
    joints: list[tuple[str, Passage, str, Passage]] = field(default_factory=list)
    problems: list[Problem] = field(default_factory=list)


def room_of(tour: Tour, scene: Scene) -> str:
    """The photograph that shapes the room this one is in."""
    main = tour.scene(scene.same_room)
    return main.id if main and main is not scene and main.outline else scene.id


def _metres(tour: Tour, scene: Scene) -> list[Point]:
    k = tour.camera_height_m
    return [(x * k, y * k) for x, y in scene.outline or []]


def _joints(tour: Tour) -> tuple[list[tuple[Scene, Passage, Scene, Passage]], list[Problem]]:
    """Doors marked from both sides, and the ones marked from only one."""
    out, problems = [], []
    seen: set[tuple[str, str]] = set()
    for scene in tour.scenes:
        for passage in scene.passages:
            other = tour.scene(passage.to)
            if other is None:
                continue
            home = room_of(tour, scene)
            back = next(
                ((s, p) for s in tour.scenes if room_of(tour, s) == room_of(tour, other)
                 for p in s.passages
                 if tour.scene(p.to) and room_of(tour, tour.scene(p.to)) == home),
                None,
            )
            if back is None:
                problems.append(Problem("one_sided", other.id, scene.id))
                continue
            there, returning = back
            if (there.id, returning.id) in seen or (scene.id, passage.id) in seen:
                continue
            seen |= {(there.id, returning.id), (scene.id, passage.id)}
            out.append((scene, passage, there, returning))
    return out, problems


def _seen_from(pose: _Pose, outline: list[Point], yaw: float) -> tuple[Point, float, int] | None:
    """Where a mark in a placed photograph lands on its room's walls."""
    around = [(x - pose.x, y - pose.y) for x, y in outline]
    hit = shape.wall_at(around, pose.heading + yaw)
    if hit is None:
        return None
    (x, y), facing, index = hit
    return (x + pose.x, y + pose.y), facing, index


def _gap(kind: str) -> float:
    return 0.0 if kind == "open_boundary" else WALL_M


def _through(
    tour: Tour, pose: _Pose, outline: list[Point], mark: Passage, there: Scene, back: Passage
) -> _Pose | None:
    """Where the photograph on the other side of a door must have been taken."""
    door = _seen_from(pose, outline, mark.yaw)
    local = shape.wall_at(_metres(tour, there), back.yaw)
    if door is None or local is None:
        return None
    (x, y), facing, _ = door
    (lx, ly), local_facing, _ = local
    heading = facing + 180.0 - local_facing
    dx, dy = shape.turn((lx, ly), heading)
    gap = _gap(mark.kind)
    return _Pose(
        x + gap * math.sin(math.radians(facing)) - dx,
        y - gap * math.cos(math.radians(facing)) - dy, heading,
    )


def _box(points: list[Point]) -> tuple[float, float, float, float]:
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    return min(xs), min(ys), max(xs), max(ys)


def _beside(
    tour: Tour, scene: Scene, main: Scene, pose: _Pose, outline: list[Point]
) -> tuple[_Pose, bool]:
    """A second photograph of a placed room: where in it, and are we sure?

    Its own outline is the same room seen from another spot. A box fits itself
    more than one way round, so whatever else both photographs show, a door to
    the same place or a window, decides between them.
    """
    mine = _metres(tour, scene)
    base = shape.axis(outline) - shape.axis(mine)
    x0, y0, x1, y1 = _box(outline)
    marks = {
        room_of(tour, tour.scene(p.to)): _seen_from(pose, outline, p.yaw)
        for p in main.passages if tour.scene(p.to)
    }
    panes = [_seen_from(pose, outline, yaw) for yaw in main.windows]
    options = []
    for quarter in range(4):
        heading = base + 90.0 * quarter
        a0, b0, a1, b1 = _box([shape.turn(p, heading) for p in mine])
        trial = _Pose((x0 + x1 - a0 - a1) / 2, (y0 + y1 - b0 - b1) / 2, heading)
        cost = abs((x1 - x0) - (a1 - a0)) + abs((y1 - y0) - (b1 - b0))
        for passage in scene.passages:
            target = tour.scene(passage.to)
            known = marks.get(room_of(tour, target)) if target else None
            here = _seen_from(trial, outline, passage.yaw)
            if known and here:
                cost += math.dist(known[0], here[0])
        for yaw in scene.windows:
            here = _seen_from(trial, outline, yaw)
            if here and any(panes):
                cost += min(math.dist(here[0], p[0]) for p in panes if p)
        options.append((cost, quarter, trial))
    options.sort(key=lambda o: o[:2])
    return options[0][2], options[1][0] - options[0][0] > 0.5


def _close(found: Assembly, errors: list[tuple[str, str, Point]], root: str) -> None:
    """Share the leftover of every loop between the rooms, least squares."""
    if len(errors) < len(found.rooms):
        return  # a tree: every door already meets exactly
    shift = {room: (0.0, 0.0) for room in found.rooms}
    for _ in range(300):
        for room in shift:
            if room == root:
                continue
            wants = [(shift[a][0] + ex, shift[a][1] + ey) for a, b, (ex, ey) in errors if b == room]
            wants += [(shift[b][0] - ex, shift[b][1] - ey) for a, b, (ex, ey) in errors if a == room]
            if wants:
                shift[room] = (
                    sum(w[0] for w in wants) / len(wants), sum(w[1] for w in wants) / len(wants)
                )
    for room, (dx, dy) in shift.items():
        found.rooms[room] = [(x + dx, y + dy) for x, y in found.rooms[room]]


def assemble(tour: Tour) -> Assembly:
    """Every confirmed room that a chain of doors reaches, put in its place."""
    joints, problems = _joints(tour)
    found = Assembly(problems=problems)
    shaped = [s for s in tour.scenes if s.outline]
    if not shaped:
        return found
    # The first, always: the sheet should not spin round when the tour is told
    # to open in another room.
    root = tour.scene(room_of(tour, shaped[0]))

    # Square to the sheet, and no further round than that takes.
    lean = -shape.axis(_metres(tour, root)) % 90.0
    found.poses[root.id] = _Pose(0.0, 0.0, lean - 90.0 if lean > 45.0 else lean)
    found.rooms[root.id] = [found.poses[root.id].place(p) for p in _metres(tour, root)]

    queue = deque([root.id])
    while queue:
        here = tour.scene(queue.popleft())
        pose, room = found.poses[here.id], room_of(tour, here)
        outline = found.rooms[room]
        for scene in tour.scenes:
            if scene.id in found.poses or room_of(tour, scene) != room or not scene.outline:
                continue
            placed, sure = _beside(tour, scene, here, pose, outline)
            found.poses[scene.id] = placed
            queue.append(scene.id)
            if not sure:
                found.problems.append(Problem("which_way", scene.id, here.id))
        for a, mark, b, back in joints:
            for near, near_mark, far, far_mark in ((a, mark, b, back), (b, back, a, mark)):
                if near is not here or not far.outline or far.id in found.poses:
                    continue
                target = room_of(tour, far)
                if target in found.rooms or target != far.id:
                    # Its room is placed, or is shaped by a photograph that this
                    # door is not in: reached from that one instead.
                    if target in found.rooms or not tour.scene(target).outline:
                        continue
                new = _through(tour, pose, outline, near_mark, far, far_mark)
                if new is None:
                    continue
                found.poses[far.id] = new
                found.rooms[target] = [new.place(p) for p in _metres(tour, far)]
                queue.append(far.id)

    before = {room: outline[0] for room, outline in found.rooms.items()}
    errors = []
    for a, mark, b, back in joints:
        if a.id not in found.poses or b.id not in found.poses:
            continue
        ra, rb = room_of(tour, a), room_of(tour, b)
        out = _seen_from(found.poses[a.id], found.rooms[ra], mark.yaw)
        into = _seen_from(found.poses[b.id], found.rooms[rb], back.yaw)
        if out is None or into is None or ra == rb:
            continue
        if abs((out[1] - into[1]) % 360.0 - 180.0) > 30.0:
            found.problems.append(Problem("crooked", b.id, a.id))
            continue
        gap = _gap(mark.kind)
        errors.append((ra, rb, (
            out[0][0] + gap * math.sin(math.radians(out[1])) - into[0][0],
            out[0][1] - gap * math.cos(math.radians(out[1])) - into[0][1],
        )))
        found.joints.append((a.id, mark, b.id, back))
    _close(found, errors, root.id)
    for scene_id, pose in found.poses.items():
        room = room_of(tour, tour.scene(scene_id))
        pose.x += found.rooms[room][0][0] - before[room][0]
        pose.y += found.rooms[room][0][1] - before[room][1]

    found.problems += _overlaps(found)
    return found


def _overlaps(found: Assembly) -> list[Problem]:
    """Rooms drawn on top of each other. Two rooms cannot share a floor, so one of
    them is the wrong shape or a door was taken for another."""
    out = []
    rooms = list(found.rooms.items())
    for i, (a, first) in enumerate(rooms):
        for b, second in rooms[i + 1:]:
            ax0, ay0, ax1, ay1 = _box(first)
            bx0, by0, bx1, by1 = _box(second)
            x0, y0, x1, y1 = max(ax0, bx0), max(ay0, by0), min(ax1, bx1), min(ay1, by1)
            if x1 - x0 < 0.3 or y1 - y0 < 0.3:
                continue
            step, shared = 0.2, 0
            for col in range(int((x1 - x0) / step)):
                for row in range(int((y1 - y0) / step)):
                    at = (x0 + (col + 0.5) * step, y0 + (row + 0.5) * step)
                    shared += shape.contains(first, at) and shape.contains(second, at)
            smaller = min(shape.area(first), shape.area(second))
            if shared * step * step > max(0.4, 0.12 * smaller):
                out.append(Problem("overlap", b, a))
    return out


# --- the plan -----------------------------------------------------------------


def type_of(label: str | None) -> str:
    """The kind of room a name is for: «اتاق خواب مهمان» is a bedroom."""
    text = " ".join((label or "").split())
    best = ("other", 0)
    for kind, words in fa.PERSIAN_LABELS.items():
        for word in words:
            if (text == word or text.startswith(word + " ")) and len(word) > best[1]:
                best = (kind, len(word))
    return best[0]


def _names(tour: Tour, rooms: list[str]) -> dict[str, str]:
    base = {}
    for room in rooms:
        scene = tour.scene(room)
        base[room] = scene.label or f"نقطه‌ی {fa.num(tour.scenes.index(scene) + 1)}"
    repeated = {n for n, count in Counter(base.values()).items() if count > 1}
    seen: Counter[str] = Counter()
    for room, name in base.items():
        if name in repeated:
            seen[name] += 1
            base[room] = f"{name} {fa.num(seen[name])}"
    return base


def build(tour: Tour) -> tuple[TourPlan | None, Assembly]:
    """The plan these photographs add up to, and what is wrong with them."""
    found = assemble(tour)
    if not found.rooms:
        return None, found

    # The sheet starts at zero, like every other plan here.
    x0 = min(_box(o)[0] for o in found.rooms.values())
    y0 = min(_box(o)[1] for o in found.rooms.values())
    for room, outline in found.rooms.items():
        found.rooms[room] = [(x - x0, y - y0) for x, y in outline]
    for pose in found.poses.values():
        pose.x -= x0
        pose.y -= y0

    names = _names(tour, list(found.rooms))
    rooms = []
    for room, outline in found.rooms.items():
        left, top, right, bottom = _box(outline)
        rooms.append(PlanRoom(
            id=room, name=names[room], type=type_of(tour.scene(room).label),
            area_sqm=round(shape.area(outline), 1),
            x0=round(left, 3), y0=round(top, 3), x1=round(right, 3), y1=round(bottom, 3),
            points=[(round(x, 3), round(y, 3)) for x, y in outline],
        ))

    doors, windows, holes, panes = [], [], [], []
    for a, mark, b, back in found.joints:
        ra, rb = room_of(tour, tour.scene(a)), room_of(tour, tour.scene(b))
        out = _seen_from(found.poses[a], found.rooms[ra], mark.yaw)
        into = _seen_from(found.poses[b], found.rooms[rb], back.yaw)
        if out is None or into is None:
            continue
        x, y = (out[0][0] + into[0][0]) / 2, (out[0][1] + into[0][1]) / 2
        doors.append(PlanDoor(a=ra, b=rb, kind=mark.kind, x=round(x, 3), y=round(y, 3)))
        holes.append((
            (x, y), out[1], mark.kind,
            shape.edges(found.rooms[ra])[out[2]], shape.edges(found.rooms[rb])[into[2]],
        ))
    for scene_id, pose in found.poses.items():
        scene = tour.scene(scene_id)
        room = room_of(tour, scene)
        for yaw in scene.windows:
            hit = _seen_from(pose, found.rooms[room], yaw)
            if hit is None or any(math.dist(hit[0], p[0]) < 1.0 for p in panes):
                continue  # the same window from a second photograph
            panes.append((hit[0], hit[1], shape.edges(found.rooms[room])[hit[2]]))
            side = ("north", "east", "south", "west")[round((hit[1] % 360) / 90) % 4]
            windows.append(PlanWindow(
                room=room, wall=side, x=round(hit[0][0], 3), y=round(hit[0][1], 3)))

    return TourPlan(
        rooms=rooms, doors=doors, windows=windows, source="photos",
        svg=_svg(rooms, holes, panes),
    ), found


def rebuild(tour: Tour) -> None:
    """Redraw the plan after a photograph changed, and re-aim every one of them.

    Leaves a surveyed plan alone. That one was drawn by somebody, on purpose.
    """
    if not tour.measured:
        return
    tour.plan, found = build(tour)
    for scene in tour.scenes:
        pose = found.poses.get(scene.id)
        if pose is None:
            scene.room_id = scene.heading = scene.x = scene.y = None
            continue
        scene.room_id = room_of(tour, scene)
        scene.x, scene.y = round(pose.x, 3), round(pose.y, 3)
        scene.heading = round((pose.heading + 180.0) % 360.0 - 180.0, 2)


def floor_area(plan: TourPlan) -> float:
    """Indoors, wall to wall: the walls themselves are in nobody's photograph."""
    return round(sum(r.area_sqm or 0 for r in plan.rooms if r.type not in OUTDOORS), 1)


# --- drawing -------------------------------------------------------------------


def _path(points: list[Point]) -> str:
    return " ".join(f"{x:.3f},{y:.3f}" for x, y in points)


def _on_wall(centre: Point, edge: tuple[Point, Point], width: float) -> tuple[Point, Point]:
    """`width` metres of an edge around a point, kept clear of its corners."""
    (x0, y0), (x1, y1) = edge
    length = math.dist(*edge)
    ux, uy = (x1 - x0) / length, (y1 - y0) / length
    half = min(width, length - 0.1) / 2
    at = (centre[0] - x0) * ux + (centre[1] - y0) * uy
    at = min(max(at, half + 0.05), length - half - 0.05)
    # Kept on the line through `centre`, which for a door is mid-wall.
    off = (centre[0] - x0) * -uy + (centre[1] - y0) * ux
    ox, oy = x0 - uy * off, y0 + ux * off
    return (ox + ux * (at - half), oy + uy * (at - half)), \
           (ox + ux * (at + half), oy + uy * (at + half))


def _shared(first: tuple[Point, Point], second: tuple[Point, Point]) -> tuple[Point, Point] | None:
    """The stretch of the first edge that runs beside the second."""
    (x0, y0), (x1, y1) = first
    length = math.dist(*first)
    ux, uy = (x1 - x0) / length, (y1 - y0) / length
    ends = sorted((x - x0) * ux + (y - y0) * uy for x, y in second)
    low, high = max(0.0, ends[0]), min(length, ends[1])
    if high - low < 0.3:
        return None
    return (x0 + ux * low, y0 + uy * low), (x0 + ux * high, y0 + uy * high)


def _band(a: Point, b: Point, half: float) -> list[Point]:
    """The rectangle `half` either side of a line."""
    length = math.dist(a, b) or 1.0
    nx, ny = -(b[1] - a[1]) / length * half, (b[0] - a[0]) / length * half
    return [(a[0] + nx, a[1] + ny), (b[0] + nx, b[1] + ny),
            (b[0] - nx, b[1] - ny), (a[0] - nx, a[1] - ny)]


def _svg(rooms: list[PlanRoom], holes: list, panes: list) -> str:
    left = min(r.x0 for r in rooms) - _PADDING
    top = min(r.y0 for r in rooms) - _PADDING
    width = max(r.x1 for r in rooms) + _PADDING - left
    height = max(r.y1 for r in rooms) + _PADDING - top
    out = [
        f'<svg xmlns="http://www.w3.org/2000/svg" class="canvas" '
        f'viewBox="{left:.3f} {top:.3f} {width:.3f} {height:.3f}" role="img" '
        f'aria-label="نقشه‌ی خانه">',
        # All the walls first and all the floors on top, so that two rooms either
        # side of one wall draw it once however nearly they agree about it.
        '<g class="shell">',
    ]
    out += [
        f'<polygon points="{_path(r.points)}" stroke-width="{WALL_M * 2:.3f}" '
        f'stroke-linejoin="miter"/>' for r in rooms
    ]
    out.append("</g>")
    for room in rooms:
        w, h = room.x1 - room.x0, room.y1 - room.y0
        size = min(0.62, max(0.2, min(w * 1.7 / max(len(room.name), 4), h / 3.2)))
        cx, cy = _middle(room.points)
        lines = [(room.name, size, "")]
        if h > size * 3.4:
            if w > size * 3:
                lines.append((f"{fa.num(round(w, 1))} × {fa.num(round(h, 1))}", size * .72, "area"))
            lines.append((f"{fa.num(room.area_sqm)} م²", size * .72, "area"))
        out.append(f'<g class="room" data-room="{escape(room.id, quote=True)}">'
                   f'<polygon points="{_path(room.points)}"/>')
        y = cy - size * 0.55 * (len(lines) - 1)
        for text, font, css in lines:
            out.append(
                f'<text x="{cx:.3f}" y="{y:.3f}" font-size="{font:.3f}" text-anchor="middle" '
                f'dominant-baseline="middle"{f" class={chr(34)}{css}{chr(34)}" if css else ""}>'
                f"{escape(text)}</text>")
            y += size * 1.1
        out.append("</g>")

    out.append('<g class="structure" pointer-events="none">')
    # Again over the floors, thinner. Two rooms with no door between them can
    # come out a few centimetres into each other, and the wall must survive it.
    out += [f'<polygon class="wall" points="{_path(r.points)}" '
            f'stroke-width="{WALL_M * 0.8:.3f}"/>' for r in rooms]
    for centre, facing, kind, edge, other in holes:
        if kind == "open_boundary":
            span = _shared(edge, other)
            if span:
                out.append(f'<polygon class="hole" points="{_path(_band(*span, WALL_M * 1.3))}"/>')
            continue
        a, b = _on_wall(centre, edge, _LEAF.get(kind, 0.85))
        out.append(f'<polygon class="hole" points="{_path(_band(a, b, WALL_M * 0.75))}"/>')
        if kind == "sliding_door":
            out.append(f'<line class="leaf" x1="{a[0]:.3f}" y1="{a[1]:.3f}" '
                       f'x2="{b[0]:.3f}" y2="{b[1]:.3f}"/>')
        elif kind != "cased_opening":
            leaf = math.dist(a, b)
            tip = (a[0] + leaf * math.sin(math.radians(facing)),
                   a[1] - leaf * math.cos(math.radians(facing)))
            cross = (tip[0] - a[0]) * (b[1] - a[1]) - (tip[1] - a[1]) * (b[0] - a[0])
            out.append(
                f'<line class="leaf" x1="{a[0]:.3f}" y1="{a[1]:.3f}" '
                f'x2="{tip[0]:.3f}" y2="{tip[1]:.3f}"/>'
                f'<path class="swing" d="M{tip[0]:.3f} {tip[1]:.3f}A{leaf:.3f} {leaf:.3f} 0 0 '
                f'{1 if cross > 0 else 0} {b[0]:.3f} {b[1]:.3f}"/>')
    for centre, facing, edge in panes:
        a, b = _on_wall(centre, edge, _WINDOW_M)
        dx = WALL_M / 2 * math.sin(math.radians(facing))
        dy = -WALL_M / 2 * math.cos(math.radians(facing))
        a, b = (a[0] + dx, a[1] + dy), (b[0] + dx, b[1] + dy)
        out.append(
            f'<polygon class="window" points="{_path(_band(a, b, WALL_M * 0.8))}"/>'
            f'<line class="pane" x1="{a[0]:.3f}" y1="{a[1]:.3f}" x2="{b[0]:.3f}" y2="{b[1]:.3f}"/>')
    out.append("</g></svg>")
    return "".join(out)


def _middle(outline: list[Point]) -> Point:
    """Somewhere inside to write the name. The centre of an L is in its corner."""
    x0, y0, x1, y1 = _box(outline)
    centre = ((x0 + x1) / 2, (y0 + y1) / 2)
    best, room = centre, -1.0
    for col in range(1, 12):
        for row in range(1, 12):
            at = (x0 + (x1 - x0) * col / 12, y0 + (y1 - y0) * row / 12)
            if not shape.contains(outline, at):
                continue
            clear = min(_distance(at, edge) for edge in shape.edges(outline))
            clear -= 0.05 * math.dist(at, centre)
            if clear > room:
                best, room = at, clear
    return best


def _distance(point: Point, edge: tuple[Point, Point]) -> float:
    (x0, y0), (x1, y1) = edge
    dx, dy = x1 - x0, y1 - y0
    t = ((point[0] - x0) * dx + (point[1] - y0) * dy) / ((dx * dx + dy * dy) or 1.0)
    t = min(max(t, 0.0), 1.0)
    return math.hypot(point[0] - x0 - t * dx, point[1] - y0 - t * dy)
