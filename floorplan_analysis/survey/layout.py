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


@dataclass(frozen=True, slots=True)
class Adjacency:
    a: str
    b: str
    kind: str
    segment: Segment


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
            rect = self.rooms.get(space.id)
            for group in space.windows:
                if group.count > 0 and not (
                    rect is not None
                    and _on_envelope(rect, self.envelope, group.wall)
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

    def on_envelope(self, space_id: str, wall: str) -> bool:
        """Whether that side of the room is part of the outer envelope."""
        r, e = self.rooms[space_id], self.envelope
        return {
            "north": abs(r.y0 - e.y0) < EPS,
            "south": abs(r.y1 - e.y1) < EPS,
            "west": abs(r.x0 - e.x0) < EPS,
            "east": abs(r.x1 - e.x1) < EPS,
        }[wall]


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


def _dissect(
    rect: Rect,
    items: list[tuple[str, float]],
    out: dict[str, Rect],
    adjacency: dict[str, set[str]],
) -> None:
    """Cut `rect` in two until every item has a rectangle of its own area."""
    if not items:
        return
    if len(items) == 1:
        out[items[0][0]] = rect
        return

    total = sum(area for _, area in items)
    index = _split_index(rect, items, adjacency)
    head, tail = items[:index], items[index:]
    head_area = sum(a for _, a in head)
    fraction = head_area / total if total > 0 else 0.5

    # Cut across the longer side, which keeps both halves closer to square.
    if rect.width >= rect.height:
        split = rect.x0 + rect.width * fraction
        _dissect(Rect(rect.x0, rect.y0, split, rect.y1), head, out, adjacency)
        _dissect(Rect(split, rect.y0, rect.x1, rect.y1), tail, out, adjacency)
    else:
        split = rect.y0 + rect.height * fraction
        _dissect(Rect(rect.x0, rect.y0, rect.x1, split), head, out, adjacency)
        _dissect(Rect(rect.x0, split, rect.x1, rect.y1), tail, out, adjacency)


# --- adjacency ---------------------------------------------------------------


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
                Adjacency(connection.from_id, connection.to_id, connection.kind, segment)
            )
    return realized, unrealized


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


def _on_envelope(rect: Rect, envelope: Rect, wall: str) -> bool:
    return {
        "north": abs(rect.y0 - envelope.y0) < EPS,
        "south": abs(rect.y1 - envelope.y1) < EPS,
        "west": abs(rect.x0 - envelope.x0) < EPS,
        "east": abs(rect.x1 - envelope.x1) < EPS,
    }[wall]


def _window_placement(
    draft: SurveyDraft, rooms: dict[str, Rect], envelope: Rect
) -> tuple[int, int]:
    """How many surveyed windows this dissection can actually draw.

    A window is only drawable when its room ends up touching the envelope edge
    it faces. Rooms whose openings all land on interior walls lose them, and
    losing a window is not cosmetic: `daylit_ratio` and `south_facing_ratio` are
    both counted per habitable room, so a dropped opening moves the natural
    light score directly.
    """
    placed = total = 0
    for space in draft.spaces:
        rect = rooms.get(space.id)
        for group in space.windows:
            if group.count <= 0:
                continue
            total += group.count
            if rect is not None and _on_envelope(rect, envelope, group.wall):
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


def _hint_satisfaction(
    draft: SurveyDraft, rooms: dict[str, Rect], envelope: Rect
) -> tuple[int, int]:
    """How many of the visitor's pinned walls this dissection honours."""
    satisfied = 0
    for hint in draft.layout_hints:
        rect = rooms.get(hint.space_id)
        if rect is not None and _on_envelope(rect, envelope, hint.wall):
            satisfied += 1
    return satisfied, len(draft.layout_hints)


def _score(
    layout_rooms: dict[str, Rect],
    realized: int,
    total: int,
    windows_placed: int,
    windows_total: int,
    shapes: dict[str, float | None],
    hints_met: int,
    hints_total: int,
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
    rate = realized / total if total else 1.0
    window_rate = windows_placed / windows_total if windows_total else 1.0
    hint_rate = hints_met / hints_total if hints_total else 1.0
    return (
        rate
        + WINDOW_WEIGHT * window_rate
        + HINT_WEIGHT * hint_rate
        - DISTORTION_WEIGHT * max(0.0, _distortion(layout_rooms, shapes))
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


def build(draft: SurveyDraft) -> Layout:
    """Best dissection found for this draft. Deterministic for a given draft."""
    if not draft.spaces:
        return Layout(envelope=_envelope_for(1.0), rooms={})

    areas = {s.id: _area_of(s) for s in draft.spaces}
    envelope = _envelope_for(sum(areas.values()))
    base_order = _walk_order(draft)
    adjacency = _adjacency_map(draft)
    shapes = _real_aspects(draft)
    total_edges = len(draft.connections)

    rng = random.Random(SEED)
    best: Layout | None = None
    best_key = -float("inf")

    for attempt in range(RESTARTS):
        order = list(base_order)
        if attempt:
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

        rooms: dict[str, Rect] = {}
        _dissect(envelope, [(i, areas[i]) for i in order], rooms, adjacency)
        rooms = _repair(draft, rooms, areas)
        realized, unrealized = _resolve(draft, rooms)
        placed, windows = _window_placement(draft, rooms, envelope)

        met, hinted = _hint_satisfaction(draft, rooms, envelope)
        key = _score(
            rooms, len(realized), total_edges, placed, windows, shapes, met, hinted
        )
        if key > best_key:
            best_key = key
            best = Layout(
                envelope=envelope,
                rooms=rooms,
                realized=realized,
                unrealized=unrealized,
                windows_placed=placed,
                windows_total=windows,
                hints_met=met,
                hints_total=hinted,
            )

    assert best is not None
    return best
