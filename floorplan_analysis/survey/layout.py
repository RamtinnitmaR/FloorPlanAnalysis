"""Turning a room list and an adjacency graph into rectangles on a sheet.

The visitor never drew anything, so the drawing has to be invented. What is
known is each room's area and which rooms connect to which — and those two
things do not determine a plan. Realising an arbitrary adjacency graph as a
rectangular dissection is not possible in general, so this aims for a schematic
that is *readable and mostly faithful* rather than one that is exact.

The approach is a slicing dissection: order the rooms by walking the graph, then
cut the envelope in two repeatedly, each cut splitting the room list at a point
that balances area. Rooms adjacent in the walk order end up adjacent on the
sheet, which is why the order is a breadth-first walk of the real graph rather
than anything arbitrary.

Whatever the dissection fails to realise is reported rather than faked. A door
drawn between two rooms that do not touch would make the image claim something
the semantic model does not, and the image is supposed to be a picture of the
model, not a second opinion.
"""

from __future__ import annotations

import random
from collections import deque
from dataclasses import dataclass, field

from ..schemas import ZONE_OF
from . import render_spec
from .model import SurveyDraft

# A door needs somewhere to go: two rooms touching along less than this are
# neighbours in the drawing but cannot carry an opening, so they do not count.
MIN_SHARED_WALL_M = 0.9

# Floating point comparisons on coordinates derived by division.
EPS = 1e-6

# Areas for spaces the visitor never measured. The dissection needs *some*
# number for every room or it cannot allocate space at all; these are ordinary
# Iranian apartment sizes, and anything drawn from them is a drawing artefact,
# never a figure that reaches the report.
DEFAULT_AREA_SQM: dict[str, float] = {
    "bedroom": 12.0, "reception": 24.0, "living": 16.0, "kitchen": 10.0,
    "dining": 9.0, "bathroom": 4.0, "toilet": 1.8, "hall": 5.0, "foyer": 3.0,
    "storage": 2.5, "closet": 1.5, "pantry": 2.0, "laundry": 3.5,
    "balcony": 5.0, "terrace": 8.0, "office": 10.0, "stair": 5.0,
    "garage": 15.0, "utility": 3.0, "porch": 5.0,
}
FALLBACK_AREA_SQM = 6.0

# --- bitten-off corners ------------------------------------------------------
#
# Not every flat is a rectangle and a slicing dissection can only fill one, so
# the corner is taken out *before* the dissection runs, not by it.
#
# The first attempt did try to make the notch an item in the dissection like any
# other room, and it does not work: `_dissect` splits the item list in two and
# cuts the rectangle to match, so whatever is at the head of the list gets a
# band across the full width or height. A band down one side is a smaller
# building, not an L. A corner has to be carved out and the remainder handed to
# the dissection as several rectangles.
VOID_PREFIX = "void:"

# How much of the site rectangle a bitten-off corner takes. A visitor knows
# which corner is missing, not its metreage, so it is asked as three sizes.
NOTCH_FRACTION: dict[str, float] = {"small": 0.10, "medium": 0.20, "large": 0.32}

# Past this the building stops being a building with a bite out of it. Two large
# notches would otherwise overlap and eat the plan.
MAX_VOID_FRACTION = 0.5

# How many candidate orderings to try. The dissection is cheap and this is a
# one-off command, so buying realisation rate with restarts is worth it: on the
# sample flat, 24 tries reach 69% of the graph and 1500 reach 92%, for well
# under a second. Seeded, so the same draft always renders identically.
RESTARTS = 1500
SEED = 20260817


@dataclass(frozen=True, slots=True)
class Rect:
    x0: float
    y0: float
    x1: float
    y1: float

    @property
    def width(self) -> float:
        return self.x1 - self.x0

    @property
    def height(self) -> float:
        return self.y1 - self.y0

    @property
    def area(self) -> float:
        return self.width * self.height

    @property
    def centre(self) -> tuple[float, float]:
        return (self.x0 + self.x1) / 2, (self.y0 + self.y1) / 2

    @property
    def aspect(self) -> float:
        """Long side over short side, so 1.0 is square and larger is worse."""
        w, h = max(self.width, EPS), max(self.height, EPS)
        return max(w / h, h / w)


@dataclass(frozen=True, slots=True)
class Segment:
    """A stretch of wall two rooms share."""

    x0: float
    y0: float
    x1: float
    y1: float
    vertical: bool

    @property
    def length(self) -> float:
        return abs(self.y1 - self.y0) if self.vertical else abs(self.x1 - self.x0)

    @property
    def midpoint(self) -> tuple[float, float]:
        return (self.x0 + self.x1) / 2, (self.y0 + self.y1) / 2


def sub_segment(seg: Segment, centre: float, length: float) -> Segment:
    """A stretch of `seg` of the given length, centred `centre` along it.

    `centre` is a fraction from 0 to 1 down the segment, so several openings can
    be spread along one wall without any of them running off the end.

    Lives here rather than in a renderer because both of them need it: the PNG
    sheet and the browser canvas have to put a door in the same place, or the
    two pictures of one survey stop agreeing.
    """
    span = seg.length
    length = min(length, span * 0.9)
    start = max(0.0, min(span - length, span * centre - length / 2))
    if seg.vertical:
        y = min(seg.y0, seg.y1)
        return Segment(seg.x0, y + start, seg.x0, y + start + length, vertical=True)
    x = min(seg.x0, seg.x1)
    return Segment(x + start, seg.y0, x + start + length, seg.y0, vertical=False)


@dataclass(frozen=True, slots=True)
class Handle:
    """One cut in the dissection, as something a finger can drag.

    `block` is the rectangle that cut divides, which is what turns a pointer
    position back into a fraction: the client needs no geometry of its own.
    """

    path: str
    segment: Segment
    block: Rect
    vertical: bool


@dataclass(frozen=True, slots=True)
class Adjacency:
    a: str
    b: str
    kind: str
    segment: Segment
    # Which of the two the leaf swings into, if the visitor said. Carried here
    # so both renderers draw the same arc from the same fact.
    swing_into: str | None = None


@dataclass
class Layout:
    envelope: Rect
    rooms: dict[str, Rect]
    realized: list[Adjacency] = field(default_factory=list)
    unrealized: list[tuple[str, str]] = field(default_factory=list)
    # Windows the dissection could place against the envelope, out of those the
    # visitor recorded. Reported rather than silently dropped: an undrawn window
    # is a room that reads as having no daylight.
    windows_placed: int = 0
    windows_total: int = 0
    hints_met: int = 0
    hints_total: int = 0
    # Corners the building does not reach. Carved out of the site rectangle
    # before any room is placed, which is what turns the envelope from a box
    # into an L or a U. Empty for an ordinary rectangular flat.
    voids: dict[str, Rect] = field(default_factory=dict)
    # Every cut in the winning dissection, so the canvas can put a drag handle
    # on each one. Geometry only — which rooms sit either side is irrelevant.
    handles: list[Handle] = field(default_factory=list)
    # The footprint as a rectilinear polygon, clockwise from the north-west, and
    # which cut shaped each rectangle.
    outline: list[tuple[float, float]] = field(default_factory=list)
    leaves: dict[Rect, str] = field(default_factory=dict)

    def cut_of(self, space_id: str) -> str | None:
        """The cut that gave this room its shape — the one to turn to rotate it.

        None when the room is the only one in its strip: nothing cut it, so
        there is nothing to turn.
        """
        path = self.leaves.get(self.rooms.get(space_id))
        if not path or path[-1] not in "LR":
            return None
        return path[:-1]

    def normalized_outline(self) -> list[list[float]]:
        """The footprint as a shape rather than a size, ready to be edited."""
        box = self.envelope
        return [
            [(x - box.x0) / max(EPS, box.width), (y - box.y0) / max(EPS, box.height)]
            for x, y in self.outline
        ]
    # The winning arrangement, stable enough to persist and re-seed from.
    order: list[str] = field(default_factory=list)

    @property
    def realization_rate(self) -> float:
        total = len(self.realized) + len(self.unrealized)
        return 1.0 if total == 0 else round(len(self.realized) / total, 3)

    @property
    def window_rate(self) -> float:
        if self.windows_total == 0:
            return 1.0
        return round(self.windows_placed / self.windows_total, 3)

    def undrawn_windows(self, draft: SurveyDraft) -> list[tuple[str, str, int]]:
        """(space id, wall, count) for every opening that had nowhere to go."""
        missing = []
        for space in draft.spaces:
            for group in space.windows:
                if group.count > 0 and not (
                    space.id in self.rooms and self.on_envelope(space.id, group.wall)
                ):
                    missing.append((space.id, group.wall, group.count))
        return missing

    def wall_segments(self, space_id: str) -> dict[str, Segment]:
        """The four sides of a room, keyed by compass wall.

        Image space, so north is the top edge — the same assumption the
        extraction passes are told to make when no north arrow is present.
        """
        r = self.rooms[space_id]
        return {
            "north": Segment(r.x0, r.y0, r.x1, r.y0, vertical=False),
            "south": Segment(r.x0, r.y1, r.x1, r.y1, vertical=False),
            "west": Segment(r.x0, r.y0, r.x0, r.y1, vertical=True),
            "east": Segment(r.x1, r.y0, r.x1, r.y1, vertical=True),
        }

    def exterior_runs(self, space_id: str, wall: str) -> list[Segment]:
        """The stretches of that wall with nothing of the flat behind them."""
        return _exterior_runs(space_id, wall, self.rooms)

    def on_envelope(self, space_id: str, wall: str) -> bool:
        """Whether any of that side of the room faces outside."""
        return bool(self.exterior_runs(space_id, wall))

    def widest_exterior_run(self, space_id: str, wall: str) -> Segment | None:
        """The stretch of outside wall an opening should be drawn on.

        A wall can now be part interior and part exterior — a room beside a
        bitten-off corner is the ordinary case — so "where does the window go"
        is no longer "the middle of the wall".
        """
        runs = self.exterior_runs(space_id, wall)
        return max(runs, key=lambda s: s.length) if runs else None


# --- areas -------------------------------------------------------------------


def _area_of(space) -> float:
    if space.area_sqm is not None:
        return space.area_sqm
    if space.width_m is not None and space.length_m is not None:
        return space.width_m * space.length_m
    return DEFAULT_AREA_SQM.get(space.type, FALLBACK_AREA_SQM)


# --- ordering ----------------------------------------------------------------


def _walk_order(draft: SurveyDraft) -> list[str]:
    """Breadth-first from the front door, so the sheet reads like the walk.

    Neighbours in this list become neighbours on the paper, which is the entire
    mechanism by which the dissection realises the graph at all.
    """
    neighbours: dict[str, list[str]] = {s.id: [] for s in draft.spaces}
    for connection in draft.connections:
        if connection.from_id in neighbours and connection.to_id in neighbours:
            neighbours[connection.from_id].append(connection.to_id)
            neighbours[connection.to_id].append(connection.from_id)

    start = draft.entry_id("front") or (draft.spaces[0].id if draft.spaces else None)
    order: list[str] = []
    seen: set[str] = set()

    def bfs(root: str) -> None:
        queue = deque([root])
        seen.add(root)
        while queue:
            current = queue.popleft()
            order.append(current)
            # Zone-sorted so private rooms leave the queue together and land in
            # the same slice: it is what puts the bedrooms on one side.
            for neighbour in sorted(
                neighbours[current], key=lambda n: (ZONE_OF.get(_type_of(draft, n), "z"), n)
            ):
                if neighbour not in seen:
                    seen.add(neighbour)
                    queue.append(neighbour)

    if start:
        bfs(start)
    # Anything the graph never reached still needs a rectangle.
    for space in draft.spaces:
        if space.id not in seen:
            bfs(space.id)
    return order


def _seeded_order(draft: SurveyDraft, live: list[str]) -> list[str]:
    """The remembered order, with anything new appended and anything gone dropped.

    `live` is a list rather than a set on purpose: iterating a set of strings is
    not stable across processes, and this feeds a layout that has to come out
    the same every time it is drawn.
    """
    kept = [i for i in draft.layout_order if i in live]
    return kept + [i for i in live if i not in set(kept)]


def _void_fractions(draft: SurveyDraft) -> list[float]:
    """Each notch as a fraction of the site rectangle, scaled down if greedy."""
    wanted = [NOTCH_FRACTION[n.size] for n in draft.layout_notches]
    total = sum(wanted)
    if total > MAX_VOID_FRACTION:
        wanted = [f * MAX_VOID_FRACTION / total for f in wanted]
    return wanted


def _type_of(draft: SurveyDraft, space_id: str) -> str:
    space = draft.by_id(space_id)
    return space.type if space else "other"


# --- dissection --------------------------------------------------------------


# How much a lopsided cut costs next to a severed adjacency. A cut edge is a
# door that cannot be drawn, so it dominates — but only up to a point, because
# minimising cuts alone peels one room off at a time and turns the plan into a
# stack of slivers.
IMBALANCE_WEIGHT = 4.0

# A room shaped worse than this reads as a corridor whatever its label says.
# Past it, every further unit of elongation is charged against the split.
TARGET_ASPECT = 2.5
ASPECT_WEIGHT = 0.4

# How much a placeable window is worth next to a drawable door. See `_score`:
# this is measured, not guessed, and the sweep is flat between 2 and 5.
WINDOW_WEIGHT = 3.0

# How much a room moving from where it was last time costs. This exists for the
# canvas: rooms are added one at a time and the whole dissection re-solves after
# each, so without a pull toward the previous answer the flat rearranges itself
# under the visitor's finger and tapping "the room I just did" stops meaning
# anything. Below the adjacency weight, because a plan that lies about which
# rooms connect is worse than one that shuffles.
STABILITY_WEIGHT = 1.4

# A hint is the visitor overruling the dissection about a room they have stood
# in, so it outweighs everything the dissection works out for itself. Not
# infinite: an unsatisfiable hint must degrade the drawing, not break it.
HINT_WEIGHT = 6.0

# What a room drawn out of proportion costs. See `_distortion`.
#
# This is where the sheet's two readers pull apart, and the choice is deliberate.
# Relaxing this to 0.15 and the swap tolerance to 0.5 makes the sample sheet
# convey 82.6 — exactly what the survey itself scores, a perfect round trip —
# but it gets there by drawing a 3.60 by 3.20 آشپزخانه as a 4.9:1 corridor.
# Holding it here costs 4.8 points of conveyed score and keeps the worst room at
# 3.4:1.
#
# The sheet loses that argument on purpose: the visitor already has the exact
# score from `fpa survey score`, which needs no image at all. What the drawing is
# for is being looked at by someone who was standing in that kitchen an hour ago.
DISTORTION_WEIGHT = 0.4


def _aspect_of(width: float, height: float) -> float:
    w, h = max(width, EPS), max(height, EPS)
    return max(w / h, h / w)


def _split_index(
    rect: Rect, items: list[tuple[str, float]], adjacency: dict[str, set[str]]
) -> int:
    """Where to cut: fewest severed adjacencies, without shredding the rooms.

    Cutting purely by area is what a treemap does, and it is why the first
    version realised barely half the graph — a corridor and the four rooms off
    it would land on opposite sides of a cut placed for balance. Cutting purely
    by min-cut is the opposite failure: it peels rooms off one at a time and
    leaves 60:1 slivers. The cost function has to hold both.
    """
    ids = [i for i, _ in items]
    total = sum(area for _, area in items) or 1.0
    horizontal = rect.width >= rect.height

    running = 0.0
    best_index, best_cost = 1, float("inf")
    for k in range(1, len(items)):
        running += items[k - 1][1]
        head, tail = set(ids[:k]), set(ids[k:])
        severed = sum(len(adjacency.get(x, set()) & tail) for x in head)
        imbalance = abs(running - total / 2) / total

        # Only a child that is a single room gets its shape fixed by this cut;
        # a child with several rooms in it will be cut again and can recover.
        fraction = running / total
        if horizontal:
            shapes = [
                (rect.width * fraction, rect.height, len(head)),
                (rect.width * (1 - fraction), rect.height, len(tail)),
            ]
        else:
            shapes = [
                (rect.width, rect.height * fraction, len(head)),
                (rect.width, rect.height * (1 - fraction), len(tail)),
            ]
        elongation = sum(
            max(0.0, _aspect_of(w, h) - TARGET_ASPECT)
            for w, h, count in shapes
            if count == 1
        )

        cost = severed + IMBALANCE_WEIGHT * imbalance + ASPECT_WEIGHT * elongation
        if cost < best_cost:
            best_index, best_cost = k, cost
    return best_index


# How far a dragged wall may be pushed. Only a *hand-edited* cut is clamped: an
# area-driven fraction of 0.05 is a legitimate closet beside a big room, and
# clamping those would redraw every plan that nobody has touched.
MIN_CUT_FRACTION = 0.12


def _dissect(
    rect: Rect,
    items: list[tuple[str, float]],
    out: dict[str, Rect],
    adjacency: dict[str, set[str]],
    cuts: dict[str, float] | None = None,
    path: str = "",
    handles: list[Handle] | None = None,
    axes: dict[str, str] | None = None,
    leaves: dict[Rect, str] | None = None,
) -> None:
    """Cut `rect` in two until every item has a rectangle of its own area.

    The recursion is a binary tree and `path` names a node in it — "0LR" is
    right child of left child of the first strip's root. That name is what
    makes a dragged wall recordable as a command rather than as coordinates:
    `cuts` replaces the area-derived fraction at a named node, and nothing else
    about the dissection has to know a person was involved.
    """
    if not items:
        return
    if len(items) == 1:
        out[items[0][0]] = rect
        if leaves is not None:
            # Keyed by the rectangle, not by the room: `_repair` and
            # `_apply_swaps` move rooms between rectangles afterwards, and what
            # a cut shapes is the rectangle.
            leaves[rect] = path
        return

    total = sum(area for _, area in items)
    index = _split_index(rect, items, adjacency)
    head, tail = items[:index], items[index:]
    head_area = sum(a for _, a in head)
    fraction = head_area / total if total > 0 else 0.5
    if cuts and path in cuts:
        fraction = min(max(cuts[path], MIN_CUT_FRACTION), 1 - MIN_CUT_FRACTION)

    # Cut across the longer side, which keeps both halves closer to square —
    # unless the visitor turned this one, which is how a room gets rotated.
    vertical = rect.width >= rect.height
    if axes and path in axes:
        vertical = axes[path] == "v"
    if vertical:
        split = rect.x0 + rect.width * fraction
        first = Rect(rect.x0, rect.y0, split, rect.y1)
        second = Rect(split, rect.y0, rect.x1, rect.y1)
        line = Segment(split, rect.y0, split, rect.y1, vertical=True)
    else:
        split = rect.y0 + rect.height * fraction
        first = Rect(rect.x0, rect.y0, rect.x1, split)
        second = Rect(rect.x0, split, rect.x1, rect.y1)
        line = Segment(rect.x0, split, rect.x1, split, vertical=False)

    if handles is not None:
        handles.append(Handle(path, line, rect, vertical))
    _dissect(first, head, out, adjacency, cuts, path + "L", handles, axes, leaves)
    _dissect(second, tail, out, adjacency, cuts, path + "R", handles, axes, leaves)


# --- adjacency ---------------------------------------------------------------


def free_spans(
    lo: float, hi: float, covered: list[tuple[float, float]]
) -> list[tuple[float, float]]:
    """The parts of [lo, hi] that no interval in `covered` reaches.

    Used for two different things that are the same thing: working out which
    part of a wall faces outside, and working out which part of it is left once
    the doorways have been cut out of it.
    """
    spans: list[tuple[float, float]] = []
    cursor = lo
    for a, b in sorted(covered):
        if a > cursor + EPS:
            spans.append((cursor, min(a, hi)))
        cursor = max(cursor, b)
        if cursor >= hi - EPS:
            break
    if cursor < hi - EPS:
        spans.append((cursor, hi))
    return [(a, b) for a, b in spans if b - a > EPS]


# Which face of a neighbour would close a given wall off.
_OPPOSITE_FACE = {"north": "y1", "south": "y0", "west": "x1", "east": "x0"}


def _exterior_runs(
    space_id: str, wall: str, rooms: dict[str, Rect]
) -> list[Segment]:
    """The stretches of that wall with no other room on the far side.

    This is what "exterior" has to mean once the plan can have a corner bitten
    out of it. The old test was "on the edge of the bounding box", which is only
    the same thing when the building fills its box: a room facing a notch is
    outside-facing, and its window is real, but the box knows nothing about it.

    On a plain rectangle the two definitions agree exactly, because the
    dissection tiles the box completely — so nothing about an ordinary flat
    moves as a result of this.
    """
    rect = rooms[space_id]
    horizontal = wall in ("north", "south")
    line = {"north": rect.y0, "south": rect.y1, "west": rect.x0, "east": rect.x1}[wall]
    face = _OPPOSITE_FACE[wall]

    covered: list[tuple[float, float]] = []
    for other_id, other in rooms.items():
        if other_id == space_id or abs(getattr(other, face) - line) > EPS:
            continue
        if horizontal:
            a, b = max(rect.x0, other.x0), min(rect.x1, other.x1)
        else:
            a, b = max(rect.y0, other.y0), min(rect.y1, other.y1)
        if b - a > EPS:
            covered.append((a, b))

    lo, hi = (rect.x0, rect.x1) if horizontal else (rect.y0, rect.y1)
    spans = free_spans(lo, hi, covered)
    if horizontal:
        return [Segment(a, line, b, line, vertical=False) for a, b in spans]
    return [Segment(line, a, line, b, vertical=True) for a, b in spans]


def _is_exterior(space_id: str, wall: str, rooms: dict[str, Rect]) -> bool:
    return bool(_exterior_runs(space_id, wall, rooms))


def _shared_segment(a: Rect, b: Rect) -> Segment | None:
    """The wall two rectangles share, if it is long enough for a door."""
    # Vertical: one's right edge is the other's left edge.
    for left, right in ((a, b), (b, a)):
        if abs(left.x1 - right.x0) < EPS:
            y0, y1 = max(left.y0, right.y0), min(left.y1, right.y1)
            if y1 - y0 >= MIN_SHARED_WALL_M:
                return Segment(left.x1, y0, left.x1, y1, vertical=True)

    # Horizontal: one's bottom edge is the other's top edge.
    for top, bottom in ((a, b), (b, a)):
        if abs(top.y1 - bottom.y0) < EPS:
            x0, x1 = max(top.x0, bottom.x0), min(top.x1, bottom.x1)
            if x1 - x0 >= MIN_SHARED_WALL_M:
                return Segment(x0, top.y1, x1, top.y1, vertical=False)

    return None


def _resolve(draft: SurveyDraft, rooms: dict[str, Rect]) -> tuple[list[Adjacency], list]:
    realized: list[Adjacency] = []
    unrealized: list[tuple[str, str]] = []
    for connection in draft.connections:
        a, b = rooms.get(connection.from_id), rooms.get(connection.to_id)
        if a is None or b is None:
            continue
        segment = _shared_segment(a, b)
        if segment is None:
            unrealized.append((connection.from_id, connection.to_id))
        else:
            realized.append(
                Adjacency(
                    connection.from_id, connection.to_id, connection.kind, segment,
                    swing_into=connection.swing_into,
                )
            )
    return realized, unrealized


def swing_side(segment: Segment, rect: Rect) -> int:
    """+1 when `rect` sits on the increasing side of `segment`, -1 otherwise.

    Which way a door's quarter-circle sweeps is the one thing about a doorway a
    drawing can get backwards while still looking plausible, so it is derived
    from the rectangles rather than assumed.
    """
    if segment.vertical:
        return 1 if rect.centre[0] > segment.x0 else -1
    return 1 if rect.centre[1] > segment.y0 else -1


# --- public ------------------------------------------------------------------


def _envelope_for(total_area: float) -> Rect:
    """A rectangle of the right area at the sheet's aspect ratio."""
    height = (total_area / render_spec.SHEET_ASPECT) ** 0.5
    return Rect(0.0, 0.0, height * render_spec.SHEET_ASPECT, height)


def _adjacency_map(draft: SurveyDraft) -> dict[str, set[str]]:
    graph: dict[str, set[str]] = {s.id: set() for s in draft.spaces}
    for connection in draft.connections:
        if connection.from_id in graph and connection.to_id in graph:
            graph[connection.from_id].add(connection.to_id)
            graph[connection.to_id].add(connection.from_id)
    return graph


def _window_placement(draft: SurveyDraft, rooms: dict[str, Rect]) -> tuple[int, int]:
    """How many surveyed windows this dissection can actually draw.

    A window is only drawable when its room ends up touching the envelope edge
    it faces. Rooms whose openings all land on interior walls lose them, and
    losing a window is not cosmetic: `daylit_ratio` and `south_facing_ratio` are
    both counted per habitable room, so a dropped opening moves the natural
    light score directly.
    """
    placed = total = 0
    for space in draft.spaces:
        for group in space.windows:
            if group.count <= 0:
                continue
            total += group.count
            if space.id in rooms and _is_exterior(space.id, group.wall, rooms):
                placed += group.count
    return placed, total


def _real_aspects(draft: SurveyDraft) -> dict[str, float | None]:
    """Each room's true proportions, where the visitor measured both sides."""
    shapes: dict[str, float | None] = {}
    for space in draft.spaces:
        if space.width_m and space.length_m:
            shapes[space.id] = _aspect_of(space.width_m, space.length_m)
        else:
            shapes[space.id] = None
    return shapes


def _distortion(
    layout_rooms: dict[str, Rect], shapes: dict[str, float | None]
) -> float:
    """How badly the worst room's drawn proportions misrepresent it.

    Penalising elongation on its own was wrong: a راهرو measured 4.50 by 1.20 is
    a 3.75:1 room, and drawing it 3.6:1 is faithful, while drawing a 3.60 by
    3.20 آشپزخانه at 4.9:1 is a lie about a nearly square room. What matters is
    the gap between a room's drawn shape and its real one — so each room gets an
    allowance from its own measurements, and only rooms the visitor never
    measured fall back to a flat target.
    """
    worst = 0.0
    for space_id, rect in layout_rooms.items():
        real = shapes.get(space_id)
        allowed = TARGET_ASPECT if real is None else max(TARGET_ASPECT, real * 1.3)
        worst = max(worst, rect.aspect - allowed)
    return worst


def _displacement(rooms: dict[str, Rect], previous: dict[str, Rect] | None,
                  envelope: Rect) -> float:
    """Mean distance a room's centre moved since the last solve, 0 to 1.

    Normalised by the envelope diagonal so the term means the same thing on a
    studio and on a villa.
    """
    if not previous:
        return 0.0
    shared = [i for i in rooms if i in previous]
    if not shared:
        return 0.0

    # Compared as fractions of the envelope, not in metres. Every new room makes
    # the envelope bigger, so in absolute terms even a perfectly stable layout
    # moves every room outward — measuring that would charge the solver for
    # something it cannot avoid and drown out the rearrangement that matters.
    def relative(rect: Rect, box: Rect) -> tuple[float, float]:
        cx, cy = rect.centre
        return (
            (cx - box.x0) / max(EPS, box.width),
            (cy - box.y0) / max(EPS, box.height),
        )

    previous_envelope = Rect(
        min(r.x0 for r in previous.values()), min(r.y0 for r in previous.values()),
        max(r.x1 for r in previous.values()), max(r.y1 for r in previous.values()),
    )
    total = 0.0
    for space_id in shared:
        ax, ay = relative(rooms[space_id], envelope)
        bx, by = relative(previous[space_id], previous_envelope)
        total += ((ax - bx) ** 2 + (ay - by) ** 2) ** 0.5
    # Divided by the unit diagonal so the term stays on a 0-1 scale.
    return total / len(shared) / (2**0.5)


def _hint_satisfaction(draft: SurveyDraft, rooms: dict[str, Rect]) -> tuple[int, int]:
    """How many of the visitor's pinned walls this dissection honours.

    Measured against the same "exterior" the windows use, because that is what a
    hint is for: the docstring on `LayoutHint` says it exists to get a room out
    to a wall its window can be drawn on. A wall facing a notch counts.
    """
    satisfied = 0
    for hint in draft.layout_hints:
        if hint.space_id in rooms and _is_exterior(hint.space_id, hint.wall, rooms):
            satisfied += 1
    return satisfied, len(draft.layout_hints)


# How far a notch may be stretched away from square. The visitor said which
# corner and roughly how big, not what shape — and leaving the shape free is
# what gives the dissection its cut positions back. See `_notch_rects`.
STRETCH_RANGE = (0.65, 1.55)


def _notch_rects(
    draft: SurveyDraft, envelope: Rect, stretch: float = 1.0
) -> dict[str, Rect]:
    """The corner blocks the building does not occupy.

    A notch of area fraction `f` is `sqrt(f)` of the width by `sqrt(f)` of the
    height when `stretch` is 1 — a scaled copy of the site rectangle, keeping
    the plan's proportions. `stretch` trades one side against the other at
    constant area.

    That freedom is the whole reason this is a parameter. The strip boundaries
    fall on the notch's edges, and the first version fixed them at a square
    corner, which pinned the top-level split of the room list to a position
    chosen by geometry rather than by the graph — worth sixteen to thirty-one
    points of drawable doors even for a notch small enough to barely change the
    outline. Letting the restarts slide the boundary hands those cuts back.
    """
    rects: dict[str, Rect] = {}
    for index, (notch, fraction) in enumerate(
        zip(draft.layout_notches, _void_fractions(draft))
    ):
        side = fraction**0.5
        # Clamped so a stretched notch cannot swallow a whole side of the plan.
        wide = min(side * stretch, 0.8)
        tall = min(fraction / wide, 0.8)
        width, height = envelope.width * wide, envelope.height * tall
        x0 = envelope.x1 - width if "east" in notch.corner else envelope.x0
        y0 = envelope.y0 if "north" in notch.corner else envelope.y1 - height
        rects[f"{VOID_PREFIX}{index}"] = Rect(x0, y0, x0 + width, y0 + height)
    return rects


def _corner_of(void: Rect, envelope: Rect) -> str:
    return ("north" if abs(void.y0 - envelope.y0) < EPS else "south") + (
        "west" if abs(void.x0 - envelope.x0) < EPS else "east"
    )


def outline_of(envelope: Rect, voids: dict[str, Rect]) -> list[tuple[float, float]]:
    """The building's footprint as a rectilinear polygon, clockwise from north-west.

    A corner with a bite out of it becomes three points where there was one, so
    a rectangle is four points, an L is six, a U is eight. Every turn is a right
    angle, and it has to stay that way: `Rect`, `_dissect` and `_shared_segment`
    are all axis-aligned, so a diagonal wall is not a shape this can draw.
    """
    by_corner = {_corner_of(void, envelope): void for void in voids.values()}
    order = (
        ("northwest", envelope.x0, envelope.y0),
        ("northeast", envelope.x1, envelope.y0),
        ("southeast", envelope.x1, envelope.y1),
        ("southwest", envelope.x0, envelope.y1),
    )
    # Each bite replaces one corner with three points. They have to be listed in
    # the direction of travel — arriving along one wall and leaving along the
    # next — or the polygon crosses itself and the scanline reads it inside out.
    steps = {
        "northwest": lambda v: [(v.x0, v.y1), (v.x1, v.y1), (v.x1, v.y0)],
        "northeast": lambda v: [(v.x0, v.y0), (v.x0, v.y1), (v.x1, v.y1)],
        "southeast": lambda v: [(v.x1, v.y0), (v.x0, v.y0), (v.x0, v.y1)],
        "southwest": lambda v: [(v.x1, v.y1), (v.x1, v.y0), (v.x0, v.y0)],
    }
    points: list[tuple[float, float]] = []
    for name, x, y in order:
        void = by_corner.get(name)
        points.extend(steps[name](void) if void else [(x, y)])
    return points


# The smallest outline worth drawing, as a fraction of its own bounding box, and
# the shortest wall. Below either, a dragged corner has folded the building in on
# itself rather than reshaped it.
MIN_OUTLINE_FILL = 0.25
MIN_WALL_FRACTION = 0.08


def move_corner(
    points: list[list[float]], index: int, x: float, y: float
) -> list[list[float]] | None:
    """Drag one corner, taking its two walls with it.

    Every angle stays a right angle: of the two neighbours, one shares this
    corner's x and the other its y, and each follows the coordinate it shares.
    Anything else would put a diagonal in the plan, which the dissection cannot
    represent at all.
    """
    if not 0 <= index < len(points):
        return None
    moved = [list(point) for point in points]
    was = list(moved[index])
    moved[index] = [x, y]
    for neighbour in ((index - 1) % len(moved), (index + 1) % len(moved)):
        if abs(moved[neighbour][0] - was[0]) < EPS:
            moved[neighbour][0] = x
        if abs(moved[neighbour][1] - was[1]) < EPS:
            moved[neighbour][1] = y
    return _settled(moved)


def move_wall(
    points: list[list[float]], index: int, position: float
) -> list[list[float]] | None:
    """Drag one outer wall sideways, keeping the corners at either end square."""
    if not 0 <= index < len(points):
        return None
    moved = [list(point) for point in points]
    other = (index + 1) % len(moved)
    axis = 0 if abs(moved[index][0] - moved[other][0]) < EPS else 1
    moved[index][axis] = moved[other][axis] = position
    return _settled(moved)


def _settled(points: list[list[float]]) -> list[list[float]] | None:
    """Renormalise an edited outline, or reject it as no longer a building."""
    box = _bounds([(x, y) for x, y in points])
    if box.width <= EPS or box.height <= EPS:
        return None
    out = [
        [(x - box.x0) / box.width, (y - box.y0) / box.height] for x, y in points
    ]
    if polygon_area([(x, y) for x, y in out]) < MIN_OUTLINE_FILL:
        return None
    for (x0, y0), (x1, y1) in zip(out, out[1:] + out[:1]):
        if abs(x0 - x1) + abs(y0 - y1) < MIN_WALL_FRACTION:
            return None
    return out


def _bounds(points: list[tuple[float, float]]) -> Rect:
    return Rect(
        min(x for x, _ in points), min(y for _, y in points),
        max(x for x, _ in points), max(y for _, y in points),
    )


def polygon_area(points: list[tuple[float, float]]) -> float:
    """The shoelace area, always positive."""
    total = 0.0
    for (x0, y0), (x1, y1) in zip(points, points[1:] + points[:1]):
        total += x0 * y1 - x1 * y0
    return abs(total) / 2


def _spans_at(points: list[tuple[float, float]], x: float) -> list[tuple[float, float]]:
    """Where a vertical line at `x` is inside the polygon.

    A scanline, which is all a rectilinear polygon needs: every horizontal edge
    that straddles `x` contributes a crossing, and the crossings pair off into
    inside runs. More than one pair means a column with a gap in it — a C or an
    H — and each run becomes its own strip.
    """
    crossings = sorted(
        y0
        for (x0, y0), (x1, y1) in zip(points, points[1:] + points[:1])
        if abs(y0 - y1) < EPS and min(x0, x1) - EPS < x < max(x0, x1) + EPS
    )
    return [
        (low, high)
        for low, high in zip(crossings[::2], crossings[1::2])
        if high - low > EPS
    ]


def _regions(envelope: Rect, voids: dict[str, Rect],
             outline: list[tuple[float, float]] | None = None) -> list[Rect]:
    """The building's footprint, cut into vertical strips the dissection can fill.

    An L, T or U outline is not a rectangle, but it is always a handful of
    strips side by side. That is the whole trick: `_dissect` never learns about
    the shape, it just gets handed several boxes instead of one.
    """
    if outline is None:
        if not voids:
            return [envelope]
        outline = outline_of(envelope, voids)

    edges = sorted({round(x, 9) for x, _ in outline})
    strips: list[Rect] = []
    for left, right in zip(edges, edges[1:]):
        if right - left <= EPS:
            continue
        for top, bottom in _spans_at(outline, (left + right) / 2):
            strips.append(Rect(left, top, right, bottom))
    return strips


def _allocate(
    order: list[str],
    areas: dict[str, float],
    regions: list[Rect],
    adjacency: dict[str, set[str]],
) -> list[list[str]] | None:
    """Split the walk order between the strips, one boundary at a time.

    The boundaries are chosen the same way `_split_index` chooses a cut, and for
    the same reason. Splitting purely by area — which is what this did first —
    costs about a fifth of the drawable doors on a fourteen-room flat: a
    corridor and the rooms off it land in different strips because that is where
    the area happened to balance, and then no door between them can be drawn.
    """
    if len(order) < len(regions):
        return None

    floor = sum(areas[i] for i in order)
    site = sum(r.area for r in regions)

    groups: list[list[str]] = []
    rest = list(order)
    for position, region in enumerate(regions[:-1]):
        quota = region.area / site * floor
        # Leave at least one room for every strip still to come.
        latest = len(rest) - (len(regions) - position - 1)
        best_index, best_cost, running = 1, float("inf"), 0.0
        for index in range(1, latest + 1):
            running += areas[rest[index - 1]]
            tail = set(rest[index:])
            severed = sum(len(adjacency.get(x, set()) & tail) for x in rest[:index])
            cost = severed + IMBALANCE_WEIGHT * abs(running - quota) / floor
            if cost < best_cost:
                best_index, best_cost = index, cost
        groups.append(rest[:best_index])
        rest = rest[best_index:]
    groups.append(rest)
    return groups


def _score(
    candidate: Layout,
    edges_total: int,
    shapes: dict[str, float | None],
    displacement: float,
) -> float:
    """Ranking for a candidate dissection.

    A single term rather than a tuple, because these genuinely trade against
    each other: a plan that draws every door but where two rooms are unreadable
    slivers is worse than one that misses a door.

    `WINDOW_WEIGHT` is set from measurement rather than taste. Building the
    draft a sheet can actually convey — the survey with every undrawn door and
    undrawn window removed — and scoring that gives the sheet's ceiling. On the
    sample flat, weighting windows at 1.0 conveys 77.8 and at 3.0 conveys 81.6,
    against 82.6 for the survey itself: trading eight points of adjacency for
    eighteen points of window placement pays, because natural light is counted
    per habitable room and recovers fully, while the doors lost cost five points
    of layout flow.
    """
    def rate(part: int, whole: int) -> float:
        return part / whole if whole else 1.0

    return (
        rate(len(candidate.realized), edges_total)
        + WINDOW_WEIGHT * rate(candidate.windows_placed, candidate.windows_total)
        + HINT_WEIGHT * rate(candidate.hints_met, candidate.hints_total)
        - DISTORTION_WEIGHT * max(0.0, _distortion(candidate.rooms, shapes))
        - STABILITY_WEIGHT * displacement
    )


# Two rooms may trade rectangles when their areas are within this much of each
# other. Wider than it sounds: the drawing is schematic, and a bedroom sitting
# in a rectangle a fifth too big is a far smaller lie than a door that cannot
# be drawn between two rooms that really do connect.
SWAP_AREA_TOLERANCE = 0.40


def _repair(
    draft: SurveyDraft, rooms: dict[str, Rect], areas: dict[str, float]
) -> dict[str, Rect]:
    """Trade rectangles between similarly-sized rooms while it helps.

    The dissection commits to a single linear order, so a room can end up one
    cut away from the neighbour it needed. Swapping two rectangles keeps the
    dissection valid — no gaps, no overlaps, the same set of rectangles — and
    is the cheapest way to recover those cases.
    """
    ids = list(rooms)
    current = dict(rooms)
    best = len(_resolve(draft, current)[0])

    def drift(space_id: str, rect: Rect) -> float:
        """How far a rectangle is from the area it is supposed to represent."""
        surveyed = areas[space_id]
        return abs(rect.area - surveyed) / max(rect.area, surveyed)

    improved = True
    while improved:
        improved = False
        for i, a in enumerate(ids):
            for b in ids[i + 1 :]:
                # Checked against each room's *own* area rather than against
                # each other: swaps compound, and two individually-legal trades
                # in sequence could otherwise leave a 10m² bedroom drawn at 16m².
                if (
                    drift(a, current[b]) > SWAP_AREA_TOLERANCE
                    or drift(b, current[a]) > SWAP_AREA_TOLERANCE
                ):
                    continue
                candidate = dict(current)
                candidate[a], candidate[b] = current[b], current[a]
                count = len(_resolve(draft, candidate)[0])
                if count > best:
                    current, best = candidate, count
                    improved = True
    return current


def _apply_swaps(draft: SurveyDraft, rooms: dict[str, Rect]) -> dict[str, Rect]:
    """Trades the visitor made by hand, applied last so nothing can undo them.

    `_repair` swaps rectangles too, to win back doors. It runs first: what it
    decides is a proposal, and this is the person overruling it.
    """
    if not draft.layout_swaps:
        return rooms
    out = dict(rooms)
    for swap in draft.layout_swaps:
        if swap.a in out and swap.b in out:
            out[swap.a], out[swap.b] = out[swap.b], out[swap.a]
    return out


def build(draft: SurveyDraft, previous: Layout | None = None) -> Layout:
    """Best dissection found for this draft.

    Deterministic for a given draft. `previous` pulls the answer toward an
    earlier one — pass the layout the visitor is currently looking at and the
    rooms they have already placed will mostly stay put as a new one is added.
    """
    if not draft.spaces:
        return Layout(envelope=_envelope_for(1.0), rooms={})

    areas = {s.id: _area_of(s) for s in draft.spaces}
    floor = sum(areas.values())
    # A footprint the visitor dragged into shape, if there is one. It is stored
    # as a shape rather than a size, so the plan still comes out at the area
    # they actually surveyed.
    drawn: list[tuple[float, float]] | None = None
    notched = bool(draft.layout_notches)

    if draft.layout_outline:
        points = [(point[0], point[1]) for point in draft.layout_outline]
        envelope = _envelope_for(floor / (polygon_area(points) or 1.0))
        drawn = [
            (envelope.x0 + x * envelope.width, envelope.y0 + y * envelope.height)
            for x, y in points
        ]
        notched = False
        if len(draft.spaces) < len(_regions(envelope, {}, drawn)):
            drawn, envelope = None, _envelope_for(floor)
    else:
        # The site rectangle has to be big enough that what is left after the
        # corners are bitten out is the floor the visitor actually surveyed.
        envelope = _envelope_for(floor / (1 - sum(_void_fractions(draft))))
        if notched:
            strip_count = len(_regions(envelope, _notch_rects(draft, envelope)))
            if len(draft.spaces) < strip_count:
                # Fewer rooms than strips. Rather than draw a strip with nothing
                # in it, the shape is dropped for now; it comes back as soon as
                # there are enough rooms to fill it.
                envelope = _envelope_for(floor)
                notched = False

    # A remembered order is the cheapest kind of stability: it survives the
    # draft being closed and reopened, which an in-memory layout does not.
    live = list(areas)
    base_order = (
        _seeded_order(draft, live) if draft.layout_order else _walk_order(draft)
    )
    adjacency = _adjacency_map(draft)
    shapes = _real_aspects(draft)
    total_edges = len(draft.connections)

    def shape(stretch: float) -> tuple[dict[str, Rect], list[Rect], list]:
        """The corners bitten out, the strips left to fill, and the outline."""
        if drawn is not None:
            return {}, _regions(envelope, {}, drawn), drawn
        if not notched:
            return {}, [envelope], outline_of(envelope, {})
        voids = _notch_rects(draft, envelope, stretch)
        return voids, _regions(envelope, voids), outline_of(envelope, voids)

    def place(
        order: list[str], strips: list[Rect],
        handles: list[Handle] | None = None,
        leaves: dict[Rect, str] | None = None,
    ) -> dict[str, Rect]:
        """One ordering, spread across the strips, cut up and repaired."""
        cells: dict[str, Rect] = {}
        groups = _allocate(order, areas, strips, adjacency) or [order]
        for index, (region, group) in enumerate(zip(strips, groups)):
            _dissect(
                region, [(i, areas[i]) for i in group], cells, adjacency,
                draft.layout_cuts, str(index), handles, draft.layout_axes, leaves,
            )
        return _apply_swaps(draft, _repair(draft, cells, areas))

    if previous is None and draft.layout_order:
        # Reopened from disk with no layout in hand. The remembered order alone
        # is not enough to hold the arrangement — it only seeds the first of
        # fifteen hundred attempts, and any of the others can win — so the
        # arrangement the visitor last saw is reconstructed from it and used as
        # the thing to stay near.
        previous = Layout(envelope=envelope, rooms=place(base_order, shape(1.0)[1]))

    rng = random.Random(SEED)
    best: Layout | None = None
    best_key = -float("inf")

    # A hand-edited wall freezes the search. `layout_cuts` names nodes of the
    # recursion tree, and a different winning attempt is a different tree — so
    # left to explore, the solver would quietly drop the correction it was just
    # given. It also stops the flat rearranging under someone who has started
    # arranging it themselves, which is worth more here than the last few
    # points of realisation.
    attempts = (
        1
        if (draft.layout_cuts or draft.layout_swaps or draft.layout_axes)
        else RESTARTS
    )

    for attempt in range(attempts):
        order = list(base_order)
        if attempt and len(order) > 1:
            # Rotate, then nudge with a couple of adjacent swaps. Rotating
            # changes which rooms fall either side of each cut; the swaps let a
            # room slip past its neighbour into the branch it needed. Both keep
            # the walk's local ordering, which is what makes it useful — a
            # plain shuffle scores far worse than either.
            pivot = rng.randrange(len(order))
            order = order[pivot:] + order[:pivot]
            for _ in range(rng.randrange(3)):
                i = rng.randrange(len(order) - 1)
                order[i], order[i + 1] = order[i + 1], order[i]
        # Both of these are free for a rectangular flat to ignore: with one
        # strip, reversing it and reshaping a notch that does not exist are
        # both no-ops, so nothing about an ordinary plan changes.
        stretch = 1.0
        if notched and attempt:
            stretch = rng.uniform(*STRETCH_RANGE)
        voids, regions, outline = shape(stretch)
        # Which strip the walk starts in. `_walk_order` starts at the front
        # door and `_allocate` hands the head of the order to the first strip,
        # so with only one direction on offer the entry cluster always lands in
        # the same place relative to the notch.
        strips = regions if attempt % 2 == 0 else regions[::-1]

        rooms = place(order, strips)
        realized, unrealized = _resolve(draft, rooms)
        placed, windows = _window_placement(draft, rooms)
        met, hinted = _hint_satisfaction(draft, rooms)

        candidate = Layout(
            envelope=envelope,
            rooms=rooms,
            realized=realized,
            unrealized=unrealized,
            windows_placed=placed,
            windows_total=windows,
            hints_met=met,
            hints_total=hinted,
            voids=voids,
            outline=outline,
            # The permutation that produced this, not a re-reading of the
            # geometry: `_dissect` is driven by the order, so only the order
            # itself reproduces the arrangement.
            order=list(order),
        )
        key = _score(
            candidate,
            total_edges,
            shapes,
            _displacement(rooms, previous.rooms if previous else None, envelope),
        )
        if key > best_key:
            best_key, best, winning_strips = key, candidate, strips

    assert best is not None
    # The cuts, collected once for the winner. Doing it inside the loop would
    # mean fifteen hundred throwaway lists for the fourteen that get used.
    handles: list[Handle] = []
    leaves: dict[Rect, str] = {}
    place(best.order, winning_strips, handles, leaves)
    best.handles, best.leaves = handles, leaves
    return best
