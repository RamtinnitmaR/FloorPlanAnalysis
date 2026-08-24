"""Drawing a survey as a floor plan the analyser can read back.

The output is aimed at two readers at once. A person should recognise their
flat; a vision model should be able to extract the same rooms, openings and
windows that went in. Where those pull apart, the model wins — this is a
measuring instrument's output, not an illustration — which is why the sheet is
plain black on white with no shading, no furniture and no styling.

Everything drawn here traces to a rule in `floorplan-generator-spec.md`:
exterior walls heavier than interior ones so Pass C can tell them apart, a swing
arc on hinged doors and nothing at all on an `open_boundary` so Pass B can tell
those apart, and type never smaller than `render_spec.MIN_LABEL_PX` so Pass A
can read it without the crop refinement having to rescue it.
"""

from __future__ import annotations

from dataclasses import dataclass

from PIL import Image, ImageDraw

from .. import fa
from . import layout as layout_mod
from . import measure, render_spec, text as text_mod
from .layout import Adjacency, Layout, Rect, Segment, sub_segment, swing_side
from .model import SurveyDraft

BACKGROUND = "white"
INK = "black"

EXTERIOR_WALL_PX = 6
INTERIOR_WALL_PX = 3

# The gap drawn for a door is that wide unless the shared wall is too short, in
# which case `sub_segment` gives it most of what there is.
DOOR_WIDTH_M = render_spec.DOOR_WIDTH_M
WINDOW_WIDTH_M = render_spec.WINDOW_WIDTH_M

MAX_LABEL_PX = 52
# Space between a room's name and its dimension string. Was 6px, which at this
# sheet size ran the two lines together: an extraction pass returned them as one
# field, «خواب اتاق\n۳،۲۰ در ۳،۵۰», rather than as a label and a dimension.
LABEL_GAP_PX = 16


@dataclass(slots=True)
class Sheet:
    """Plan metres to sheet pixels."""

    scale: float
    offset_x: float
    offset_y: float

    def px(self, x: float, y: float) -> tuple[float, float]:
        return self.offset_x + x * self.scale, self.offset_y + y * self.scale

    def length(self, metres: float) -> float:
        return metres * self.scale


def _sheet_for(envelope: Rect) -> Sheet:
    usable_w = render_spec.SHEET_WIDTH_PX - 2 * render_spec.SHEET_MARGIN_PX
    usable_h = render_spec.SHEET_HEIGHT_PX - 2 * render_spec.SHEET_MARGIN_PX
    scale = min(usable_w / envelope.width, usable_h / envelope.height)
    drawn_w, drawn_h = envelope.width * scale, envelope.height * scale
    return Sheet(
        scale=scale,
        offset_x=(render_spec.SHEET_WIDTH_PX - drawn_w) / 2 - envelope.x0 * scale,
        offset_y=(render_spec.SHEET_HEIGHT_PX - drawn_h) / 2 - envelope.y0 * scale,
    )


# --- primitives --------------------------------------------------------------


def _line(draw: ImageDraw.ImageDraw, sheet: Sheet, seg: Segment, width: int, fill=INK):
    draw.line([sheet.px(seg.x0, seg.y0), sheet.px(seg.x1, seg.y1)], fill=fill, width=width)


def _erase(draw: ImageDraw.ImageDraw, sheet: Sheet, seg: Segment, width: int):
    """Cut a hole in a wall already drawn, so an opening reads as a gap."""
    _line(draw, sheet, seg, width + 2, fill=BACKGROUND)


def _dashed(draw: ImageDraw.ImageDraw, sheet: Sheet, seg: Segment, width: int, dashes=6):
    x0, y0 = sheet.px(seg.x0, seg.y0)
    x1, y1 = sheet.px(seg.x1, seg.y1)
    for i in range(dashes):
        if i % 2:
            continue
        a, b = i / dashes, (i + 1) / dashes
        draw.line(
            [(x0 + (x1 - x0) * a, y0 + (y1 - y0) * a),
             (x0 + (x1 - x0) * b, y0 + (y1 - y0) * b)],
            fill=INK, width=width,
        )


# --- openings ----------------------------------------------------------------


def _draw_door(
    draw: ImageDraw.ImageDraw, sheet: Sheet, seg: Segment, kind: str, into: int = 1
):
    """One opening, drawn so Pass B can tell which of the five kinds it is.

    `into` is which side of the wall the leaf sweeps into: +1 for the room at
    increasing x (or y), -1 for the other one.
    """
    if kind == "open_boundary":
        # No wall at all between the two spaces: erase the whole shared run and
        # draw nothing. This is what makes an آشپزخانه اپن read as one space.
        _erase(draw, sheet, seg, INTERIOR_WALL_PX)
        return

    gap = sub_segment(seg, 0.5, DOOR_WIDTH_M)
    _erase(draw, sheet, gap, INTERIOR_WALL_PX)

    if kind == "cased_opening":
        # Jambs only: a framed gap with no leaf.
        tick = sheet.length(0.12)
        for point in ((gap.x0, gap.y0), (gap.x1, gap.y1)):
            px, py = sheet.px(*point)
            if gap.vertical:
                draw.line([(px - tick, py), (px + tick, py)], fill=INK, width=INTERIOR_WALL_PX)
            else:
                draw.line([(px, py - tick), (px, py + tick)], fill=INK, width=INTERIOR_WALL_PX)
        return

    if kind == "pocket_door":
        # The leaf slides into the wall, so it is drawn inside the wall line.
        _dashed(draw, sheet, gap, INTERIOR_WALL_PX)
        return

    leaf = sheet.length(DOOR_WIDTH_M)
    hx, hy = sheet.px(gap.x0, gap.y0)

    if kind == "sliding_door":
        # A panel parked alongside the opening, offset off the wall line.
        offset = sheet.length(0.12) * into
        if gap.vertical:
            draw.line([(hx + offset, hy), (hx + offset, hy + leaf)], fill=INK, width=INTERIOR_WALL_PX)
        else:
            draw.line([(hx, hy + offset), (hx + leaf, hy + offset)], fill=INK, width=INTERIOR_WALL_PX)
        return

    # swing_door and exterior_door: leaf plus the quarter-circle it sweeps.
    # The hinge is the low end of the gap, so the arc always runs from the leaf
    # tip round to the far end of the opening — a quarter turn between two of
    # the four compass points, and which quarter is what `into` decides.
    if gap.vertical:
        tip, far = (0 if into > 0 else 180), 90
        draw.line([(hx + leaf * into, hy), (hx, hy)], fill=INK, width=INTERIOR_WALL_PX)
    else:
        tip, far = (90 if into > 0 else 270), 0
        draw.line([(hx, hy + leaf * into), (hx, hy)], fill=INK, width=INTERIOR_WALL_PX)
    start = tip if (far - tip) % 360 == 90 else far
    draw.arc([hx - leaf, hy - leaf, hx + leaf, hy + leaf],
             start, start + 90, fill=INK, width=2)


def _draw_window(draw: ImageDraw.ImageDraw, sheet: Sheet, seg: Segment):
    """A frame set into the wall, with a pane line through it.

    The conventional symbol, and drawn this way for a reason: the first version
    put two thin lines *outside* the wall thickness, and a real extraction pass
    picked up five of eleven windows from it. Floating parallel lines read as
    stray geometry; a rectangle straddling the wall reads as an opening in it.
    """
    _erase(draw, sheet, seg, EXTERIOR_WALL_PX)

    half = EXTERIOR_WALL_PX / 2 + 3
    x0, y0 = sheet.px(seg.x0, seg.y0)
    x1, y1 = sheet.px(seg.x1, seg.y1)
    if seg.vertical:
        draw.rectangle([x0 - half, y0, x1 + half, y1], outline=INK, width=2)
    else:
        draw.rectangle([x0, y0 - half, x1, y1 + half], outline=INK, width=2)
    draw.line([(x0, y0), (x1, y1)], fill=INK, width=2)


# --- text --------------------------------------------------------------------


def _text_block(label: str, dimension: str | None, available_px: int) -> Image.Image:
    """The label over its dimension string, drawn on a transparent tile.

    Built separately from the sheet so it can be rotated before it lands — a
    narrow room gets its text turned to run along the long axis, which is what
    a draughtsman does and what keeps a «بالکن» from writing itself across two
    neighbouring rooms.
    """
    shaped_label = text_mod.shape(label)
    label_px = text_mod.fit_size(
        shaped_label, available_px, MAX_LABEL_PX, render_spec.MIN_LABEL_PX
    )
    label_w, label_h = text_mod.text_size(shaped_label, label_px)

    shaped_dim = text_mod.shape(dimension) if dimension else None
    dim_px = dim_w = dim_h = 0
    if shaped_dim:
        dim_px = text_mod.fit_size(
            shaped_dim,
            available_px,
            max(render_spec.MIN_DIMENSION_PX, int(label_px * 0.8)),
            render_spec.MIN_DIMENSION_PX,
        )
        dim_w, dim_h = text_mod.text_size(shaped_dim, dim_px)

    width = max(label_w, dim_w) + 8
    height = label_h + (LABEL_GAP_PX + dim_h if shaped_dim else 0) + 8
    tile = Image.new("RGBA", (width, height), (255, 255, 255, 0))
    pen = ImageDraw.Draw(tile)

    pen.text((width / 2, 4 + label_h / 2), shaped_label,
             font=text_mod.load_font(label_px), fill=INK, anchor="mm")
    if shaped_dim:
        pen.text((width / 2, 4 + label_h + LABEL_GAP_PX + dim_h / 2), shaped_dim,
                 font=text_mod.load_font(dim_px), fill=INK, anchor="mm")
    return tile


def _overlaps(a: tuple[int, int, int, int], b: tuple[int, int, int, int]) -> bool:
    return not (a[2] <= b[0] or b[2] <= a[0] or a[3] <= b[1] or b[3] <= a[1])


def _free_position(
    desired: tuple[int, int], size: tuple[int, int], placed: list
) -> tuple[int, int]:
    """The nearest spot to `desired` where this tile hits nothing already drawn.

    A 1.6 square metre سرویس بهداشتی on a 124 square metre sheet has no room for
    its own name, so its label has to go somewhere. Letting labels overlap would
    be the worst outcome of all: two room names on top of each other is text the
    vision pass reads as neither.
    """
    w, h = size
    for radius in range(0, 400, 12):
        for dx, dy in ((0, -radius), (0, radius), (-radius, 0), (radius, 0)):
            x, y = desired[0] + dx, desired[1] + dy
            box = (x, y, x + w, y + h)
            if x < 4 or y < 4:
                continue
            if x + w > render_spec.SHEET_WIDTH_PX - 4:
                continue
            if y + h > render_spec.SHEET_HEIGHT_PX - 4:
                continue
            if not any(_overlaps(box, other) for other in placed):
                return x, y
    return desired


def _draw_room_text(
    image: Image.Image,
    draw: ImageDraw.ImageDraw,
    sheet: Sheet,
    rect: Rect,
    label: str,
    dimension: str | None,
    placed: list,
):
    room_w = int(sheet.length(rect.width))
    room_h = int(sheet.length(rect.height))
    cx, cy = sheet.px(*rect.centre)

    tile = _text_block(label, dimension, int(room_w * 0.92))
    # A tall narrow room reads better with the text turned; only worth it when
    # the block genuinely does not fit across, since upright text is easier for
    # both a person and the vision pass.
    if tile.width > room_w and room_h > room_w:
        rotated = _text_block(label, dimension, int(room_h * 0.92)).rotate(
            90, expand=True
        )
        if rotated.height <= room_h:
            tile = rotated

    desired = (int(cx - tile.width / 2), int(cy - tile.height / 2))
    x, y = _free_position(desired, tile.size, placed)
    box = (x, y, x + tile.width, y + tile.height)

    # An opaque backing so a displaced label stays readable over whatever wall
    # it has been pushed onto.
    draw.rectangle(box, fill=BACKGROUND)
    image.paste(tile, (x, y), tile)
    placed.append(box)

    moved = abs(x - desired[0]) + abs(y - desired[1])
    if moved > 12:
        # Leader line back to the room it belongs to, or the label would be
        # attached to whatever it happens to be sitting on.
        draw.line(
            [(x + tile.width / 2, y + tile.height / 2), (cx, cy)], fill=INK, width=1
        )


def _draw_north_arrow(draw: ImageDraw.ImageDraw):
    """The arrow glyph alone, with no caption.

    It used to be captioned «شمال», and the extraction pass read that word as a
    room label — twice, on one sheet. Pass A only needs to see that an arrow is
    present to set `north_arrow_present`, and any text outside the envelope is
    text competing with the room labels for its attention.
    """
    x = render_spec.SHEET_WIDTH_PX - render_spec.SHEET_MARGIN_PX // 2
    y = render_spec.SHEET_MARGIN_PX // 2
    size = 46
    draw.polygon(
        [(x, y - size), (x - size * 0.4, y + size * 0.5), (x, y + size * 0.15),
         (x + size * 0.4, y + size * 0.5)],
        outline=INK, fill=INK,
    )
    # A ring around it, so the shape reads as a compass mark rather than as a
    # stray triangle that might be a furniture symbol.
    draw.ellipse(
        [x - size * 0.75, y - size * 1.3, x + size * 0.75, y + size * 0.8],
        outline=INK, width=3,
    )


# --- the sheet ---------------------------------------------------------------


def _swing_direction(plan: Layout, adjacency: Adjacency) -> int:
    """Which side of the wall the leaf sweeps into.

    Falls back to the room on the increasing side when nobody said, which is
    what the drawing did before the question existed — a guess, but a stated
    one, rather than a claim dressed up as an answer.
    """
    target = adjacency.swing_into
    if target is None or target not in plan.rooms:
        return 1
    return swing_side(adjacency.segment, plan.rooms[target])


def render(draft: SurveyDraft, layout: Layout | None = None) -> Image.Image:
    """A plan sheet for this draft, at the size the pipeline reads without resizing."""
    if (problem := text_mod.requirements_error()) is not None:
        raise text_mod.ShapingUnavailable(problem)

    plan = layout or layout_mod.build(draft)
    image = Image.new(
        "RGB", (render_spec.SHEET_WIDTH_PX, render_spec.SHEET_HEIGHT_PX), BACKGROUND
    )
    draw = ImageDraw.Draw(image)
    sheet = _sheet_for(plan.envelope)

    # Interior walls first, as every room's own outline; the outer wall is then
    # overdrawn heavier so Pass C can separate outer from inner. Run by run
    # rather than as one rectangle, because with a corner bitten out of the plan
    # the outline is no longer a box and drawing one would tell Pass C the
    # building reaches somewhere it does not.
    for rect in plan.rooms.values():
        draw.rectangle([sheet.px(rect.x0, rect.y0), sheet.px(rect.x1, rect.y1)],
                       outline=INK, width=INTERIOR_WALL_PX)
    for space_id in plan.rooms:
        for wall in ("north", "south", "east", "west"):
            for run in plan.exterior_runs(space_id, wall):
                _line(draw, sheet, run, EXTERIOR_WALL_PX)

    # Openings cut through the walls just drawn.
    for adjacency in plan.realized:
        _draw_door(draw, sheet, adjacency.segment, adjacency.kind,
                   _swing_direction(plan, adjacency))

    # Windows, spread along whichever outer wall the visitor said they face.
    for space in draft.spaces:
        if space.id not in plan.rooms:
            continue
        for group in space.windows:
            edge = (
                plan.widest_exterior_run(space.id, group.wall)
                if group.count > 0
                else None
            )
            if edge is None:
                continue
            for i in range(group.count):
                centre = (i + 1) / (group.count + 1)
                _draw_window(draw, sheet, sub_segment(edge, centre, WINDOW_WIDTH_M))

    # Front door, on the outer wall of whichever space the visitor entered.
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
            into = swing_side(outer, plan.rooms[entry])
            _draw_door(draw, sheet, sub_segment(outer, 0.5, DOOR_WIDTH_M),
                       "swing_door", into)

    # Biggest rooms claim their spot first, so a label that has to be displaced
    # is always the one from the room with least space to spare.
    placed: list[tuple[int, int, int, int]] = []
    for space in sorted(
        draft.spaces,
        key=lambda s: plan.rooms[s.id].area if s.id in plan.rooms else 0.0,
        reverse=True,
    ):
        if space.id not in plan.rooms:
            continue
        _draw_room_text(
            image, draw, sheet, plan.rooms[space.id],
            fa.space_name(space.label, space.type),
            measure.format_dimension(space.width_m, space.length_m, space.area_sqm),
            placed,
        )

    if draft.north_known:
        _draw_north_arrow(draw)

    _draw_sheet_notes(draw, draft, plan)
    return image


def _draw_sheet_notes(draw: ImageDraw.ImageDraw, draft: SurveyDraft, plan: Layout):
    """Total area, and an honest note about anything the dissection could not draw."""
    font = text_mod.load_font(30)
    y = render_spec.SHEET_HEIGHT_PX - render_spec.SHEET_MARGIN_PX // 2

    if draft.listing_area_sqm is not None:
        draw.text(
            (render_spec.SHEET_WIDTH_PX // 2, y),
            text_mod.shape(f"متراژ کل: {measure.format_area(draft.listing_area_sqm)}"),
            font=font, fill=INK, anchor="mm",
        )

    if plan.unrealized:
        # A count, deliberately without the room names. Naming them here put
        # room names in the margin, and the extraction pass read those as extra
        # rooms — inventing a second پذیرایی and a second آشپزخانه on a sheet
        # that had one of each. Which doors are missing still reaches the person
        # who asked for the drawing, through `fpa survey render`'s own output;
        # it just no longer competes with the labels inside the plan.
        draw.text(
            (render_spec.SHEET_MARGIN_PX // 2, y),
            text_mod.shape(
                f"{fa.num(len(plan.unrealized))} در در این شماتیک جا نشد"
            ),
            font=text_mod.load_font(24), fill=INK, anchor="lm",
        )


def save(draft: SurveyDraft, path: str, layout: Layout | None = None) -> Image.Image:
    image = render(draft, layout)
    image.save(path, format="PNG")
    return image
