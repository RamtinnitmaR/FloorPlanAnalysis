"""The live plan, as clickable SVG.

`render.py` draws a sheet for a vision model to read back, which is why it has
to shape Persian by hand and size type against a pixel floor. This draws the
same layout for a person to tap, and gets three things for free by being SVG in
a browser rather than a PNG:

  - every room is a link, so selecting one needs no JavaScript at all;
  - the browser does the bidirectional text, so the canvas has none of the
    optional shaping dependencies the PNG needs;
  - the selected room is a CSS class rather than a second render.

The drawing is in three layers, and the order is not cosmetic. The first
version put the openings down first and then drew each room's outline over the
top of them, so every door and every window was painted out by the wall it was
supposed to be a hole in — they were all in the file and none of them could be
seen. Here the doorways are subtracted from the walls before the walls are
drawn, so a gap is genuinely a gap rather than something covered over, and the
symbols go on last.

Coordinates come straight out of `layout.py` in metres, and the viewBox does the
scaling. Nothing here decides where a room goes.
"""

from __future__ import annotations

from xml.sax.saxutils import escape

from ... import fa
from .. import render_spec
from ..layout import Layout, Rect, Segment, free_spans, sub_segment, swing_side
from ..model import SurveyDraft

PADDING_M = 0.6

# Wall weights in metres, so they scale with the viewBox like everything else.
EXTERIOR_WALL_M = 0.22
INTERIOR_WALL_M = 0.10

DOOR_WIDTH_M = render_spec.DOOR_WIDTH_M
WINDOW_WIDTH_M = render_spec.WINDOW_WIDTH_M

WALLS = ("north", "south", "east", "west")

# How far a sliding door's panel and a window's frame stand off the wall line.
OFFSET_M = 0.14

# How wide a wall has to be to be grabbable. Far wider than the wall it sits on,
# because the target is a fingertip on a phone rather than a mouse pointer.
HANDLE_GRIP_M = 0.5

# The corners of the building are the one handle drawn rather than hidden: a
# wall you can push is discoverable by pushing it, but nobody tries dragging a
# corner that gives no sign of being draggable.
CORNER_GRIP_M = 0.34


# Rough advance width of one Persian glyph, as a fraction of the type size, in
# a system UI face. An estimate because SVG cannot measure text on the server —
# but sizing on the room alone is what put «سرویس بهداشتی» halfway across the
# flat next door, so an estimate beats no measurement at all.
GLYPH_EM = 0.5

# Below this the label stops being readable on a phone, so a name that still
# does not fit is allowed to overhang rather than shrink into nothing.
MIN_LABEL_M = 0.26


def _label_size(rect: Rect, name: str) -> float:
    """Type that fits the room — by its shape and by the length of its name."""
    by_shape = min(rect.width, rect.height) * 0.22
    by_width = rect.width * 0.9 / max(1, len(name) * GLYPH_EM)
    return max(MIN_LABEL_M, min(0.62, by_shape, by_width))


def _fits(rect: Rect, text: str, size: float) -> bool:
    return len(text) * GLYPH_EM * size <= rect.width * 0.95


def _span(seg: Segment) -> tuple[float, float]:
    """A segment's extent along its own axis, low end first."""
    return (
        (min(seg.y0, seg.y1), max(seg.y0, seg.y1))
        if seg.vertical
        else (min(seg.x0, seg.x1), max(seg.x0, seg.x1))
    )


def _along(seg: Segment, lo: float, hi: float) -> Segment:
    """Rebuild a piece of a segment from an interval along its axis."""
    if seg.vertical:
        return Segment(seg.x0, lo, seg.x0, hi, vertical=True)
    return Segment(lo, seg.y0, hi, seg.y0, vertical=False)


def _wall_of(rect: Rect, seg: Segment) -> str | None:
    """Which of a room's four walls a segment lies along, if any."""
    eps = 1e-6
    if seg.vertical:
        if abs(rect.x1 - seg.x0) < eps:
            return "east"
        if abs(rect.x0 - seg.x0) < eps:
            return "west"
    else:
        if abs(rect.y1 - seg.y0) < eps:
            return "south"
        if abs(rect.y0 - seg.y0) < eps:
            return "north"
    return None


# --- what is cut out of the walls --------------------------------------------


class _Openings:
    """Every hole in every wall, indexed by the wall it is in.

    Built before anything is drawn, because the walls have to know where the
    holes are in order to leave them out — which is the difference between a
    doorway and a line drawn on top of a doorway.
    """

    def __init__(self) -> None:
        self.cuts: dict[tuple[str, str], list[tuple[float, float]]] = {}
        self.doors: list[tuple[Segment, str, int]] = []
        self.windows: list[Segment] = []

    def _cut(self, plan: Layout, seg: Segment) -> None:
        lo, hi = _span(seg)
        for space_id, rect in plan.rooms.items():
            wall = _wall_of(rect, seg)
            if wall is not None:
                self.cuts.setdefault((space_id, wall), []).append((lo, hi))

    def door(self, plan: Layout, seg: Segment, kind: str, into: int) -> None:
        # An `open_boundary` is not a doorway in a wall, it is the absence of
        # the wall: the whole shared run goes, and no symbol replaces it.
        gap = seg if kind == "open_boundary" else sub_segment(seg, 0.5, DOOR_WIDTH_M)
        self._cut(plan, gap)
        if kind != "open_boundary":
            self.doors.append((gap, kind, into))

    def window(self, plan: Layout, seg: Segment) -> None:
        self._cut(plan, seg)
        self.windows.append(seg)


def window_segments(
    draft: SurveyDraft, plan: Layout
) -> list[tuple[str, str, Segment]]:
    """(space id, wall, segment) for every window the plan has room to draw.

    Public because the virtual tour aims photographs at these, and it has to be
    aiming at the same windows this draws.
    """
    out = []
    for space in draft.spaces:
        if space.id not in plan.rooms:
            continue
        for group in space.windows:
            if group.count <= 0:
                continue
            edge = plan.widest_exterior_run(space.id, group.wall)
            if edge is None:
                # Nowhere to put it. Silently dropping this is what made the
                # canvas look like a flat with no daylight; `undrawn_windows`
                # reports it and the panel offers to move the room.
                continue
            for index in range(group.count):
                centre = (index + 1) / (group.count + 1)
                out.append(
                    (space.id, group.wall, sub_segment(edge, centre, WINDOW_WIDTH_M))
                )
    return out


def _collect(draft: SurveyDraft, plan: Layout) -> _Openings:
    out = _Openings()

    for adjacency in plan.realized:
        target = adjacency.swing_into
        into = (
            swing_side(adjacency.segment, plan.rooms[target])
            if target in plan.rooms
            else 1
        )
        out.door(plan, adjacency.segment, adjacency.kind, into)

    for _, _, segment in window_segments(draft, plan):
        out.window(plan, segment)

    entry = draft.entry_id("front")
    if entry and entry in plan.rooms:
        outer = next(
            (
                run
                for wall in ("south", "west", "north", "east")
                if (run := plan.widest_exterior_run(entry, wall))
            ),
            None,
        )
        if outer is not None:
            out.door(
                plan,
                sub_segment(outer, 0.5, DOOR_WIDTH_M),
                "swing_door",
                swing_side(outer, plan.rooms[entry]),
            )

    return out


# --- drawing -----------------------------------------------------------------


def _line(seg: Segment, cls: str, width: float) -> str:
    return (
        f'<line x1="{seg.x0:.3f}" y1="{seg.y0:.3f}" '
        f'x2="{seg.x1:.3f}" y2="{seg.y1:.3f}" '
        f'class="{cls}" stroke-width="{width:.3f}"/>'
    )


def _walls(plan: Layout, openings: _Openings, selected: str | None) -> list[str]:
    """Every wall, with the doorways left out of it.

    Each interior wall is drawn twice, once from each side, which costs nothing
    and means the selected room's outline can simply be drawn last.
    """
    out: list[str] = []
    order = [i for i in plan.rooms if i != selected] + (
        [selected] if selected in plan.rooms else []
    )
    for space_id in order:
        mark = " selected" if space_id == selected else ""
        sides = plan.wall_segments(space_id)
        for wall in WALLS:
            seg = sides[wall]
            lo, hi = _span(seg)
            holes = openings.cuts.get((space_id, wall), [])
            outside = [_span(run) for run in plan.exterior_runs(space_id, wall)]
            for a, b in outside:
                for piece in free_spans(a, b, holes):
                    out.append(_line(_along(seg, *piece), f"wall outer{mark}",
                                     EXTERIOR_WALL_M))
            for a, b in free_spans(lo, hi, outside):
                for piece in free_spans(a, b, holes):
                    out.append(_line(_along(seg, *piece), f"wall inner{mark}",
                                     INTERIOR_WALL_M))
    return out


def _door_symbol(gap: Segment, kind: str, into: int) -> list[str]:
    """The leaf, or the jambs, or the panel — whatever this kind of door shows."""
    lo, hi = _span(gap)
    length = hi - lo
    if gap.vertical:
        hinge = (gap.x0, lo)
        tip = (gap.x0 + length * into, lo)
        far = (gap.x0, hi)
        jamb = [((gap.x0 - 0.12, y), (gap.x0 + 0.12, y)) for y in (lo, hi)]
        panel = Segment(gap.x0 + OFFSET_M * into, lo,
                        gap.x0 + OFFSET_M * into, hi, vertical=True)
    else:
        hinge = (lo, gap.y0)
        tip = (lo, gap.y0 + length * into)
        far = (hi, gap.y0)
        jamb = [((x, gap.y0 - 0.12), (x, gap.y0 + 0.12)) for x in (lo, hi)]
        panel = Segment(lo, gap.y0 + OFFSET_M * into,
                        hi, gap.y0 + OFFSET_M * into, vertical=False)

    if kind == "cased_opening":
        return [
            f'<line x1="{a[0]:.3f}" y1="{a[1]:.3f}" x2="{b[0]:.3f}" y2="{b[1]:.3f}" '
            f'class="jamb" stroke-width="{INTERIOR_WALL_M:.3f}"/>'
            for a, b in jamb
        ]

    if kind == "pocket_door":
        # The leaf slides away into the wall, so it is shown inside the wall line.
        return [
            f'<line x1="{gap.x0:.3f}" y1="{gap.y0:.3f}" '
            f'x2="{gap.x1:.3f}" y2="{gap.y1:.3f}" class="pocket" '
            f'stroke-width="{INTERIOR_WALL_M:.3f}"/>'
        ]

    if kind == "sliding_door":
        return [_line(panel, "leaf", INTERIOR_WALL_M)]

    # A hinged door: the leaf, plus the quarter-circle it sweeps. Which side of
    # the wall that quarter is on is the whole point of asking.
    cross = ((tip[0] - hinge[0]) * (far[1] - hinge[1])
             - (tip[1] - hinge[1]) * (far[0] - hinge[0]))
    sweep = 1 if cross > 0 else 0
    return [
        f'<line x1="{hinge[0]:.3f}" y1="{hinge[1]:.3f}" '
        f'x2="{tip[0]:.3f}" y2="{tip[1]:.3f}" class="leaf" '
        f'stroke-width="{INTERIOR_WALL_M:.3f}"/>',
        f'<path d="M {tip[0]:.3f} {tip[1]:.3f} A {length:.3f} {length:.3f} 0 0 '
        f'{sweep} {far[0]:.3f} {far[1]:.3f}" class="swing"/>',
    ]


def _window_symbol(seg: Segment) -> str:
    """A frame straddling the wall with a pane line through it.

    Not a thick stroke along the wall, which is what this was: at the width of
    an exterior wall, on the line of an exterior wall, it is indistinguishable
    from the wall itself.
    """
    lo, hi = _span(seg)
    half = EXTERIOR_WALL_M / 2 + 0.04
    if seg.vertical:
        rect = (seg.x0 - half, lo, half * 2, hi - lo)
    else:
        rect = (lo, seg.y0 - half, hi - lo, half * 2)
    return (
        f'<rect x="{rect[0]:.3f}" y="{rect[1]:.3f}" '
        f'width="{rect[2]:.3f}" height="{rect[3]:.3f}" class="window"/>'
        f'<line x1="{seg.x0:.3f}" y1="{seg.y0:.3f}" '
        f'x2="{seg.x1:.3f}" y2="{seg.y1:.3f}" class="pane"/>'
    )


# --- the whole plan ----------------------------------------------------------


def svg(
    draft: SurveyDraft,
    plan: Layout,
    selected: str | None = None,
    *,
    height_px: int = 460,
    editable: bool = True,
) -> str:
    """The whole plan as one SVG element, with each room a link.

    `editable=False` is the plan for somebody who is only looking: no drag
    handles, no "you have not answered this yet" colouring, and rooms that are
    groups rather than links, since `?room=` means nothing outside the canvas.
    """
    if not plan.rooms:
        return (
            f'<svg class="canvas" viewBox="0 0 10 6" height="{height_px}" '
            f'role="img" aria-label="نقشه هنوز خالی است">'
            f'<text x="5" y="3" text-anchor="middle" font-size="0.5" fill="#9aa0aa">'
            f"هنوز فضایی ثبت نشده</text></svg>"
        )

    envelope = plan.envelope
    view = (
        f"{envelope.x0 - PADDING_M} {envelope.y0 - PADDING_M} "
        f"{envelope.width + 2 * PADDING_M} {envelope.height + 2 * PADDING_M}"
    )
    out: list[str] = [
        f'<svg class="canvas" viewBox="{view}" height="{height_px}" '
        f'preserveAspectRatio="xMidYMid meet" xmlns="http://www.w3.org/2000/svg" '
        # So a room dragged past the edge of the plan can be turned into "pin it
        # to that wall" without the client owning any geometry of its own.
        f'data-envelope="{envelope.x0:.3f} {envelope.y0:.3f} '
        f'{envelope.x1:.3f} {envelope.y1:.3f}">'
    ]

    openings = _collect(draft, plan)
    lost = {space_id for space_id, _, _ in plan.undrawn_windows(draft)}

    # Layer one: the rooms. The only layer that takes a tap.
    for space in draft.spaces:
        rect = plan.rooms.get(space.id)
        if rect is None:
            continue

        classes = ["room"]
        if space.id == selected:
            classes.append("selected")
        if editable and (not space.has_size or not space.envelope_checked):
            classes.append("incomplete")
        if editable and space.id in lost:
            classes.append("window-lost")

        name = fa.space_name(space.label, space.type)
        size = _label_size(rect, name)
        cx, cy = rect.centre

        # The room is the link. A tap anywhere inside it selects it, which is
        # the whole interaction on a phone.
        tag = f'a href="?room={space.id}"' if editable else "g"
        out.append(
            f'<{tag} class="{" ".join(classes)}" data-room="{space.id}">'
        )
        out.append(
            f'<rect x="{rect.x0:.3f}" y="{rect.y0:.3f}" '
            f'width="{rect.width:.3f}" height="{rect.height:.3f}"/>'
        )
        area_text = None
        if space.has_size:
            area = space.area_sqm or (space.width_m or 0) * (space.length_m or 0)
            area_text = f"{fa.num(round(area, 1))} م²"
        # A second line only when there is room for one. A سرویس بهداشتی of a
        # metre and a half cannot hold its own name, let alone its area, and two
        # overhanging lines are far harder to read than one.
        stacked = area_text is not None and (
            _fits(rect, area_text, size * 0.72) and rect.height > size * 2.6
        )
        offset = size * 0.62 if stacked else 0.0

        out.append(
            f'<text x="{cx:.3f}" y="{cy - offset:.3f}" font-size="{size:.3f}" '
            f'text-anchor="middle" dominant-baseline="middle">{escape(name)}</text>'
        )
        if stacked:
            out.append(
                f'<text x="{cx:.3f}" y="{cy + size * 0.72:.3f}" '
                f'font-size="{size * 0.72:.3f}" text-anchor="middle" '
                f'dominant-baseline="middle" class="area">'
                f"{escape(area_text)}</text>"
            )
        out.append("</a>" if editable else "</g>")

    # Layers two and three take no clicks at all. Without this the walls and
    # the door arcs sit over the links and swallow taps meant for the room.
    out.append('<g class="structure" pointer-events="none">')
    out.extend(_walls(plan, openings, selected))
    for gap, kind, into in openings.doors:
        out.extend(_door_symbol(gap, kind, into))
    for seg in openings.windows:
        out.append(_window_symbol(seg))
    out.append("</g>")

    # Drag handles, last and on top. Invisible until touched, but they take
    # pointer events, which is why they cannot live in the layer above that is
    # explicitly deaf to them.
    if editable and plan.handles:
        out.append('<g class="handles">')
        for handle in plan.handles:
            block = handle.block
            out.append(
                f'<line x1="{handle.segment.x0:.3f}" y1="{handle.segment.y0:.3f}" '
                f'x2="{handle.segment.x1:.3f}" y2="{handle.segment.y1:.3f}" '
                f'class="handle" stroke-width="{HANDLE_GRIP_M:.3f}" '
                f'data-cut="{escape(handle.path)}" '
                f'data-axis="{"v" if handle.vertical else "h"}" '
                f'data-lo="{(block.x0 if handle.vertical else block.y0):.3f}" '
                f'data-hi="{(block.x1 if handle.vertical else block.y1):.3f}"/>'
            )
        out.append("</g>")

    # The outline, as points to pull and walls to push. Every angle stays a
    # right angle by construction on the server, so there is nothing here that
    # can make a diagonal.
    #
    # Only once there is a shape to refine. Moving the corners of a four-point
    # rectangle leaves a rectangle — the outline is stored as a shape and scaled
    # back to the surveyed floor area, so the drag provably cannot change
    # anything, and a control that does nothing is worse than no control. The
    # shape question is what puts the first step in the outline.
    if editable and len(plan.outline) > 4:
        out.append('<g class="outline-handles">')
        points = plan.outline
        for index, (x, y) in enumerate(points):
            out.append(
                f'<circle cx="{x:.3f}" cy="{y:.3f}" r="{CORNER_GRIP_M:.3f}" '
                f'class="corner" data-corner="{index}"/>'
            )
        for index, ((x0, y0), (x1, y1)) in enumerate(
            zip(points, points[1:] + points[:1])
        ):
            out.append(
                f'<line x1="{x0:.3f}" y1="{y0:.3f}" x2="{x1:.3f}" y2="{y1:.3f}" '
                f'class="handle outer" stroke-width="{HANDLE_GRIP_M:.3f}" '
                f'data-wall="{index}" '
                f'data-axis="{"v" if abs(x0 - x1) < 1e-6 else "h"}"/>'
            )
        out.append("</g>")

    if draft.north_known:
        # Top of the sheet is north, the same assumption the extraction passes
        # are given, so the arrow is a fact about the drawing not a decoration.
        x = envelope.x1 + PADDING_M * 0.4
        y = envelope.y0 - PADDING_M * 0.2
        out.append(
            f'<path d="M {x:.3f} {y - 0.55:.3f} l 0.2 0.7 l -0.2 -0.18 '
            f'l -0.2 0.18 z" class="north"/>'
        )

    out.append("</svg>")
    return "".join(out)
