"""The shape of a room, read off its photograph.

This is what lets a tour have a floor plan when nobody has one: a 360° camera
held level sees every wall at once, and a point on the floor `p` degrees below
the horizon is exactly `height / tan(p)` away. So the outline of the floor in
the photograph *is* the room's plan, up to one number, the height of the lens.

Two things live here. `measure` and friends are that geometry, and are exact.
`guess` proposes an outline so the agent corrects a drawing rather than making
one. It looks for the box whose edges best match the lines in the picture, which
works on rooms that are boxes and whose ceiling can be seen. It is a first
draft, shown as one, and nothing is built on it until the agent has agreed.

Everything is in the photograph's own frame, in **camera heights**: x to the
right of the middle of the image, y towards its back, the lens at the origin.
Metres come later (`Tour.camera_height_m`), so correcting the height rescales
the whole plan and redraws nothing.
"""

from __future__ import annotations

import itertools
import math
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    # Only `guess` looks at a picture. Drawing a finished plan goes through this
    # module too, and a server that only shows tours needs no image library.
    from PIL import Image

Point = tuple[float, float]


@dataclass(frozen=True, slots=True)
class Shape:
    outline: list[Point]
    # From the lens up to the ceiling, in camera heights.
    ceiling: float
    # Mean evidence along the edges, 0 to 1. Comparable between photographs.
    score: float


# A wall this far off square is a slanted wall. Nearer than that it is a tap
# that missed by a centimetre.
SQUARE_WITHIN_DEG = 12.0


# --- geometry ----------------------------------------------------------------


def floor_point(yaw: float, pitch: float) -> Point | None:
    """What the floor is at, in the direction of a point below the horizon."""
    if pitch > -3.0:
        return None
    distance = 1.0 / math.tan(math.radians(-pitch))
    return distance * math.sin(math.radians(yaw)), -distance * math.cos(math.radians(yaw))


def yaw_of(point: Point) -> float:
    return math.degrees(math.atan2(point[0], -point[1]))


def edges(outline: list[Point]) -> list[tuple[Point, Point]]:
    return list(zip(outline, outline[1:] + outline[:1]))


def area(outline: list[Point]) -> float:
    return abs(sum(a[0] * b[1] - b[0] * a[1] for a, b in edges(outline))) / 2


def contains(outline: list[Point], point: Point) -> bool:
    x, y = point
    inside = False
    for (x0, y0), (x1, y1) in edges(outline):
        if (y0 > y) != (y1 > y) and x < (x1 - x0) * (y - y0) / (y1 - y0) + x0:
            inside = not inside
    return inside


def wall_at(outline: list[Point], yaw: float) -> tuple[Point, float, int] | None:
    """Where the line of sight at `yaw` meets a wall: the point, which way that
    wall faces *out* of the room (a bearing), and which edge it is.

    The nearest hit is the wall you see. This is why a door is marked by one tap
    at any height: the outline already knows how far away it is.
    """
    dx, dy = math.sin(math.radians(yaw)), -math.cos(math.radians(yaw))
    best = None
    for index, ((x0, y0), (x1, y1)) in enumerate(edges(outline)):
        ex, ey = x1 - x0, y1 - y0
        cross = dx * ey - dy * ex
        if abs(cross) < 1e-9:
            continue
        along = (x0 * ey - y0 * ex) / cross
        share = (x0 * dy - y0 * dx) / cross
        if along > 1e-6 and -1e-9 <= share <= 1 + 1e-9 and (best is None or along < best[0]):
            best = (along, index, ex, ey)
    if best is None:
        return None
    along, index, ex, ey = best
    length = math.hypot(ex, ey)
    # Of the edge's two normals, the one going the way we are looking.
    nx, ny = ey / length, -ex / length
    if nx * dx + ny * dy < 0:
        nx, ny = -nx, -ny
    return (along * dx, along * dy), math.degrees(math.atan2(nx, -ny)), index


def axis(outline: list[Point]) -> float:
    """The direction the walls run in, 0 to 90, weighted by their length.

    Only by the walls that agree with each other. One slanted wall would
    otherwise lean on the average and tilt every square corner with it.
    """
    walls = [
        (math.degrees(math.atan2(x1 - x0, -(y1 - y0))) % 90.0, math.hypot(x1 - x0, y1 - y0))
        for (x0, y0), (x1, y1) in edges(outline)
    ]

    def agree(angle: float) -> list[tuple[float, float]]:
        near = [((a - angle + 45.0) % 90.0 - 45.0, length) for a, length in walls]
        return [(off, length) for off, length in near if abs(off) < SQUARE_WITHIN_DEG]

    best = max((a for a, _ in walls), key=lambda a: sum(length for _, length in agree(a)))
    group = agree(best)
    total = sum(length for _, length in group) or 1.0
    return (best + sum(off * length for off, length in group) / total) % 90.0


def turn(point: Point, degrees: float) -> Point:
    """Rotated clockwise, as bearings are."""
    c, s = math.cos(math.radians(degrees)), math.sin(math.radians(degrees))
    return point[0] * c - point[1] * s, point[0] * s + point[1] * c


def squared(outline: list[Point]) -> list[Point]:
    """The outline with its nearly-square corners made square.

    Taps on a photograph are a degree out here and there, and a plan drawn from
    them raw looks like a mistake. Walls that really do slant are left alone.
    """
    if len(outline) < 3:
        return outline
    lean = axis(outline)
    points = [turn(p, -lean) for p in outline]
    kinds = []
    for (x0, y0), (x1, y1) in edges(points):
        angle = math.degrees(math.atan2(abs(y1 - y0), abs(x1 - x0)))
        kinds.append("h" if angle < SQUARE_WITHIN_DEG else
                     "v" if angle > 90 - SQUARE_WITHIN_DEG else "")
    out = [list(p) for p in points]
    count = len(points)
    for kind, along in (("h", 1), ("v", 0)):
        done: set[int] = set()
        for start in range(count):
            if kinds[start] != kind or start in done:
                continue
            # A run of edges in one direction is one wall with a spare corner.
            run = [start]
            while kinds[(run[-1] + 1) % count] == kind and len(run) < count:
                run.append((run[-1] + 1) % count)
            while kinds[(run[0] - 1) % count] == kind and len(run) < count:
                run.insert(0, (run[0] - 1) % count)
            done.update(run)
            corners = {c for e in run for c in (e, (e + 1) % count)}
            level = sum(points[c][along] for c in corners) / len(corners)
            for c in corners:
                out[c][along] = level
    return [turn((x, y), lean) for x, y in out]


# --- a first guess -----------------------------------------------------------

_WIDTH, _HEIGHT = 1024, 512
_STEP = 1.055
# Wall distances from 0.4 to 9 camera heights: 60 cm to 13 m.
_NEAREST, _COUNT = 0.4, 59
# Ceilings from 2.2 to 3.9 m above the floor, for a lens at 1.5 m.
_RISE = range(round(math.log(0.46, _STEP)), round(math.log(1.6, _STEP)) + 1)
_USUAL_RISE = 0.82
_SIDE = 84
# The gradient at which a line counts for half. Saturating on purpose: the edge of
# a rug is no more of a wall for being high in contrast.
_SOFT = 5.0
_KEEP = 7
_TRY = 8
# Furniture stands on the floor. Hardly anything hides the ceiling.
_CEILING_WEIGHT = 2.0
_CORNERS = 0.35


class _Lines:
    """How much each pixel looks like part of a line, in a given direction."""

    def __init__(self, image: Image.Image) -> None:
        from PIL import Image, ImageFilter

        small = image.convert("L").resize((_WIDTH, _HEIGHT), Image.BILINEAR)
        small = small.filter(ImageFilter.GaussianBlur(1.2))
        self.dx = small.filter(ImageFilter.Kernel(
            (3, 3), (-1, 0, 1, -2, 0, 2, -1, 0, 1), scale=2.5, offset=128)).tobytes()
        # Pillow reads a kernel bottom row first, so this is "below minus above".
        self.dy = small.filter(ImageFilter.Kernel(
            (3, 3), (1, 2, 1, 0, 0, 0, -1, -2, -1), scale=2.5, offset=128)).tobytes()
        self._columns: dict[int, list[float]] = {}

    def along(self, x: float, y: float, slope: float) -> float:
        """0 to 1: is there a line through here with this slope?"""
        column, row = int(x) % _WIDTH, min(max(int(y), 1), _HEIGHT - 2)
        norm = math.sqrt(1.0 + slope * slope)
        best = 0.0
        # A pixel either side: the guess is on a grid and the line is not.
        for shift in (-1, 0, 1):
            at = min(max(row + shift, 1), _HEIGHT - 2) * _WIDTH + column
            value = abs((self.dy[at] - 128) - slope * (self.dx[at] - 128)) / norm
            if value > best:
                best = value
        return best / (best + _SOFT)

    def upright(self, yaw: float, low: float, high: float) -> float:
        """The same, for a vertical line between two pitches."""
        column = round((yaw / 360.0 + 0.5) * _WIDTH) % _WIDTH
        sums = self._columns.get(column)
        if sums is None:
            sums = [0.0]
            for row in range(_HEIGHT):
                at = row * _WIDTH
                value = max(
                    abs(self.dx[at + (column + shift) % _WIDTH] - 128) for shift in (-1, 0, 1)
                )
                sums.append(sums[-1] + value / (value + _SOFT))
            self._columns[column] = sums
        top = int((0.5 - high / 180.0) * _HEIGHT)
        bottom = max(top + 1, int((0.5 - low / 180.0) * _HEIGHT))
        return (sums[bottom] - sums[top]) / (bottom - top)


def _direction(lines: _Lines) -> float:
    """Which way the walls run, in degrees from the middle of the image.

    Every horizontal line in the room, wherever it is, points at the horizon in
    the direction it runs. So each edge in the picture votes for one direction,
    and in a room with square corners the votes pile up ninety degrees apart.
    """
    votes = [0.0] * 180
    for row in range(int(_HEIGHT * 0.12), int(_HEIGHT * 0.86), 2):
        pitch = (0.5 - (row + 0.5) / _HEIGHT) * math.pi
        cp, sp = math.cos(pitch), math.sin(pitch)
        if abs(sp) < 0.08:
            continue
        at = row * _WIDTH
        for column in range(1, _WIDTH - 1, 2):
            gx, gy = lines.dx[at + column] - 128, lines.dy[at + column] - 128
            strength = abs(gx) + abs(gy)
            # The filter stops at 127, and a clipped gradient points elsewhere.
            if strength < 9 or gx in (-128, 127) or gy in (-128, 127):
                continue
            # The line runs across the gradient. In the sphere's tangent plane a
            # step in x covers cos(pitch) as much as a step in y does.
            run_x, run_y = -gy * cp, float(gx)
            norm = math.hypot(run_x, run_y)
            run_x, run_y = run_x / norm, run_y / norm
            yaw = ((column + 0.5) / _WIDTH - 0.5) * 2 * math.pi
            cy, sy = math.cos(yaw), math.sin(yaw)
            ray = (cp * sy, sp, cp * cy)
            tangent = (run_x * cy + run_y * sp * sy, -run_y * cp, -run_x * sy + run_y * sp * cy)
            normal = (
                ray[1] * tangent[2] - ray[2] * tangent[1],
                ray[2] * tangent[0] - ray[0] * tangent[2],
                ray[0] * tangent[1] - ray[1] * tangent[0],
            )
            # An upright line's plane is upright too and says nothing here.
            if abs(normal[1]) < 0.12:
                continue
            towards = math.degrees(math.atan2(-normal[2], normal[0]))
            votes[int(((towards % 90.0) * 2)) % 180] += min(strength, 30)
    smooth = [
        sum(votes[(i + d) % 180] * w for d, w in ((-2, 1), (-1, 2), (0, 3), (1, 2), (2, 1)))
        for i in range(180)
    ]
    peak = max(range(180), key=smooth.__getitem__)
    around = [(d, votes[(peak + d) % 180]) for d in range(-3, 4)]
    total = sum(w for _, w in around) or 1.0
    return (peak + 0.5 + sum(d * w for d, w in around) / total) / 2 % 90.0


def _profile(lines: _Lines, facing: float, distance: float, sign: int) -> list[float]:
    """Running evidence along one wall's edge with the ceiling (+1) or floor (-1)."""
    sums = [0.0]
    for t in range(-_SIDE, _SIDE, 2):
        angle = math.radians(t + 1)
        reach = math.cos(angle) / distance
        pitch = sign * math.atan(reach)
        x = ((facing + t + 1) / 360.0 + 0.5) * _WIDTH
        y = (0.5 - pitch / math.pi) * _HEIGHT
        slope = sign * math.sin(angle) / distance / (1 + reach * reach) * (2 * _HEIGHT / _WIDTH)
        sums.append(sums[-1] + lines.along(x, y, slope))
    return sums


def _between(sums: list[float], left: float, right: float) -> tuple[float, int]:
    a = max(0, int((left + _SIDE) / 2))
    b = min(len(sums) - 1, max(a + 1, int((right + _SIDE) / 2)))
    return sums[b] - sums[a], b - a


def _prior(rise: float, ceiling: float | None) -> float:
    expected, width = (ceiling, 0.05) if ceiling else (_USUAL_RISE, 0.45)
    return -0.12 * min(4.0, (math.log(rise / expected) / width) ** 2)


def _score(
    lines: _Lines, lean: float, walls: list[float], rise: float, ceiling: float | None
) -> float:
    """How well one exact box matches the picture."""
    found = total = up = 0.0
    for k, here in enumerate(walls):
        facing = lean + 90.0 * k
        left, right = walls[k - 1], walls[(k + 1) % 4]
        start, end = -math.atan(left / here), math.atan(right / here)
        steps = max(4, round((end - start) / 0.035))
        for i in range(steps):
            angle = start + (end - start) * (i + 0.5) / steps
            x = ((facing + math.degrees(angle)) / 360.0 + 0.5) * _WIDTH
            for sign, height, weight in ((1, rise, _CEILING_WEIGHT), (-1, 1.0, 1.0)):
                reach = math.cos(angle) * height / here
                slope = sign * math.sin(angle) * height / here / (1 + reach * reach)
                y = (0.5 - sign * math.atan(reach) / math.pi) * _HEIGHT
                found += weight * lines.along(x, y, slope)
                total += weight
        far = math.hypot(here, right)
        up += lines.upright(
            facing + math.degrees(end),
            -math.degrees(math.atan(1 / far)), math.degrees(math.atan(rise / far)),
        )
    return found / total + _CORNERS * up / 4 + _prior(rise, ceiling)


def _settle(lines: _Lines, lean: float, walls: list[float], rise: float, ceiling: float | None):
    """Slide the box about until it stops getting better."""
    now = [*walls, rise, lean]
    best = _score(lines, lean, walls, rise, ceiling)
    for step in (0.03, 0.015, 0.007):
        for _ in range(3):
            before = best
            for index in range(6):
                for sign in (1, -1):
                    trial = list(now)
                    if index == 5:
                        trial[5] += sign * step * 20
                    else:
                        trial[index] *= 1 + sign * step
                    score = _score(lines, trial[5], trial[:4], trial[4], ceiling)
                    if score > best:
                        best, now = score, trial
                        break
            if best - before < 1e-4:
                break
    return best, now


def guess(image: Image.Image, *, ceiling: float | None = None) -> Shape:
    """The box that best explains the lines in a level, full-sphere photograph.

    `ceiling` is what the agent settled on for another room of the same flat.
    Ceilings are nearly always at one height, and knowing it removes the largest
    ambiguity there is: a low near box and a high far one look alike.
    """
    lines = _Lines(image)
    lean = _direction(lines)
    facings = [lean + 90.0 * k for k in range(4)]
    grid = [_NEAREST * _STEP ** i for i in range(_COUNT)]
    floor = [[_profile(lines, f, d, -1) for d in grid] for f in facings]
    # Ceiling distances are divided by the rise, which on this grid is a shift.
    top = _RISE[-1]
    ceil = [
        [_profile(lines, f, _NEAREST * _STEP ** (i - top), +1)
         for i in range(_COUNT + top - _RISE[0])]
        for f in facings
    ]

    # Every rise, and for each the few best distances per wall, scored from the
    # running sums. Coarse: it is here to not miss the right box.
    found: list[tuple[float, tuple[int, ...], int]] = []
    for m in _RISE:
        prior = _prior(_STEP ** m, ceiling)
        choices = []
        for k in range(4):
            single = []
            for i in range(_COUNT):
                c, n = _between(ceil[k][i - m + top], -40, 40)
                f, _ = _between(floor[k][i], -40, 40)
                single.append((_CEILING_WEIGHT * c + f) / n)
            peaks = [i for i in range(_COUNT) if single[i] >= max(single[max(0, i - 1):i + 2])]
            choices.append(sorted(peaks, key=single.__getitem__, reverse=True)[:_KEEP])
        here_best: tuple[float, tuple[int, ...], int] | None = None
        for walls in itertools.product(*choices):
            total = steps = 0.0
            for k, i in enumerate(walls):
                here = grid[i]
                left = -math.degrees(math.atan(grid[walls[k - 1]] / here))
                right = math.degrees(math.atan(grid[walls[(k + 1) % 4]] / here))
                c, n = _between(ceil[k][i - m + top], left, right)
                f, _ = _between(floor[k][i], left, right)
                total += _CEILING_WEIGHT * c + f
                steps += (1 + _CEILING_WEIGHT) * n
            score = total / steps + prior
            if here_best is None or score > here_best[0]:
                here_best = (score, walls, m)
        found.append(here_best)

    found.sort(reverse=True)
    score, (a, b, c, d, rise, lean) = max(
        _settle(lines, lean, [grid[i] for i in walls], _STEP ** m, ceiling)
        for _, walls, m in found[:_TRY]
    )
    corners = ((b, -a), (b, c), (-d, c), (-d, -a))
    return Shape(outline=[turn(p, lean) for p in corners], ceiling=rise, score=score)


def guess_file(path: Path, *, ceiling: float | None = None) -> Shape:
    from PIL import Image

    with Image.open(path) as image:
        return guess(image, ceiling=ceiling)
