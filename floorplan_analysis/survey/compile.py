"""SurveyDraft -> PassA/PassB/PassC.

Everything downstream of extraction already works on those three models, so
compiling into them means a surveyed house goes through exactly the same
derivation, scoring and reporting code as a photographed plan. No scoring rule
knows the difference, and none should: a bedroom with no window is the same
finding whether a model read it off a drawing or a visitor said it out loud.

Two things this module is careful about:

  - **The master bedroom.** `derive._pick_master` looks for a hint in the
    printed label before falling back to the largest area. A draft records the
    answer as a flag, so the label is rewritten to carry the hint — otherwise
    the flag would be silently dropped and the privacy category with it.
  - **Not laundering estimates.** An apportioned or estimated area becomes a
    real `dimension_text`, because the visitor confirmed it and the scoring
    thresholds need a number. But `provenance` stays on the draft and
    `provenance_caveats` turns anything softer than a measurement into a report
    line, so nothing arrives at the reader looking better sourced than it is.
"""

from __future__ import annotations

import hashlib
import json

from .. import fa
from ..schemas import (
    BBox,
    ExteriorEntry,
    ExteriorOpening,
    ImageMeta,
    LevelChange,
    Opening,
    PassA,
    PassB,
    PassC,
    PlanInfo,
    SpaceEnvelope,
    SpaceInventory,
    Stair,
    StatedArea,
)
from . import measure
from .model import SurveyDraft, SurveySpace

# The hint `derive._pick_master` searches for. Any of `fa.MASTER_LABEL_HINTS`
# would do; this is the one an Iranian plan actually prints.
MASTER_LABEL = "اتاق خواب مستر"

# Provenance values that are the visitor's judgement rather than a measurement.
SOFT_PROVENANCE = frozenset({"apportioned", "estimated", "paced"})


def _label_for(space: SurveySpace) -> str:
    """The Persian label this space would carry if it were printed on a plan."""
    label = space.label or fa.SPACE_TYPE.get(space.type, space.type)
    if space.is_master and not any(
        hint in label.lower() for hint in fa.MASTER_LABEL_HINTS
    ):
        return MASTER_LABEL
    return label


def _placeholder_bboxes(count: int) -> list[BBox]:
    """Non-degenerate boxes on a grid.

    `SpaceInventory` requires a bbox and `ingest.crop_region` rejects a
    degenerate one, but nothing in derivation or scoring reads these — they
    exist so the model validates. `layout.py` computes boxes that mean something
    when there is a drawing to make.
    """
    columns = max(1, int(count**0.5 + 0.999))
    rows = max(1, (count + columns - 1) // columns)
    boxes = []
    for i in range(count):
        col, row = i % columns, i // columns
        boxes.append(
            BBox(
                x0=round(col / columns, 4),
                y0=round(row / rows, 4),
                x1=round((col + 1) / columns, 4),
                y1=round((row + 1) / rows, 4),
            )
        )
    return boxes


def _overall_dimensions(draft: SurveyDraft) -> list[str]:
    """What would be printed along the sheet edges.

    Only emitted when the visitor gave a listing area — inventing an envelope
    from the room areas would be a number nobody stated.
    """
    if draft.listing_area_sqm is None:
        return []
    return [measure.format_area(draft.listing_area_sqm)]


def compile_pass_a(draft: SurveyDraft) -> PassA:
    boxes = _placeholder_bboxes(len(draft.spaces))
    stated = (
        StatedArea(
            text=measure.format_area(draft.listing_area_sqm),
            value_sqm=draft.listing_area_sqm,
        )
        if draft.listing_area_sqm is not None
        else StatedArea(text=None, value_sqm=None)
    )

    spaces = [
        SpaceInventory(
            id=space.id,
            label_verbatim=_label_for(space),
            type=space.type,
            dimension_text=measure.format_dimension(
                space.width_m, space.length_m, space.area_sqm
            ),
            ceiling_note=None,
            # A person standing in the room is not guessing at a label the way a
            # model squinting at 40px of text is. The uncertainty in a survey is
            # in the numbers, and provenance carries that.
            confidence=1.0,
            bbox=box,
        )
        for space, box in zip(draft.spaces, boxes, strict=True)
    ]

    return PassA(
        plan=PlanInfo(
            level=draft.level,
            unit_system="metric",
            printed_overall_dimensions=_overall_dimensions(draft),
            stated_total_area=stated,
            north_arrow_present=draft.north_known,
            label_legibility="high",
        ),
        spaces=spaces,
    )


def compile_pass_b(draft: SurveyDraft) -> PassB:
    known = {s.id for s in draft.spaces}
    return PassB(
        openings=[
            Opening(
                **{
                    "from": c.from_id,
                    "to": c.to_id,
                    "kind": c.kind,
                    "confidence": 1.0,
                }
            )
            # `SpaceGraph.build` drops edges to unknown ids anyway; dropping them
            # here too keeps the compiled artifact honest rather than carrying a
            # dangling reference that silently disappears one layer down.
            for c in draft.connections
            if c.from_id in known and c.to_id in known and c.from_id != c.to_id
        ],
        exterior_entries=[
            ExteriorEntry(space_id=e.space_id, role=e.role)
            for e in draft.entries
            if e.space_id in known
        ],
        stairs=[
            Stair(
                id=s.id,
                adjacent_space_id=s.adjacent_space_id,
                direction=s.direction,
                enclosed=s.enclosed,
            )
            for s in draft.stairs
        ],
        level_changes=[
            LevelChange(location=lc.location, step_count=lc.step_count)
            for lc in draft.level_changes
        ],
    )


def compile_pass_c(draft: SurveyDraft) -> PassC:
    """Envelope data for the spaces whose windows were actually asked about.

    A space the visitor never got to is left out entirely rather than emitted
    with an empty opening list. The difference matters: `signals._has_envelope`
    treats a missing space as unknown and an empty one as "no windows here",
    which is the difference between an unresolved signal and a penalty.
    """
    return PassC(
        spaces=[
            SpaceEnvelope(
                id=space.id,
                exterior_walls=list(space.exterior_walls),
                openings_to_outside=[
                    ExteriorOpening(wall=w.wall, kind="window", count=w.count)
                    for w in space.windows
                    if w.count > 0
                ],
                fixtures=list(space.fixtures),
            )
            for space in draft.spaces
            if space.envelope_checked
        ]
    )


def compile_all(draft: SurveyDraft) -> tuple[PassA, PassB, PassC]:
    return compile_pass_a(draft), compile_pass_b(draft), compile_pass_c(draft)


def draft_sha256(draft: SurveyDraft) -> str:
    """A stable id for a draft, standing in for an image's content hash."""
    payload = json.dumps(draft.model_dump(), sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def synthetic_image_meta(draft: SurveyDraft) -> ImageMeta:
    """`Report` is built around an image that, for a survey, does not exist.

    The dimensions describe the plan `render.py` would produce from this draft,
    so the figure quoted in the report is the one a rendered sheet would have
    rather than a zero that reads as a bug.
    """
    from . import render_spec

    return ImageMeta(
        sha256=draft_sha256(draft),
        original_width=render_spec.SHEET_WIDTH_PX,
        original_height=render_spec.SHEET_HEIGHT_PX,
        working_width=render_spec.SHEET_WIDTH_PX,
        working_height=render_spec.SHEET_HEIGHT_PX,
        long_edge_px=max(render_spec.SHEET_WIDTH_PX, render_spec.SHEET_HEIGHT_PX),
        aspect_ratio=round(
            render_spec.SHEET_WIDTH_PX / render_spec.SHEET_HEIGHT_PX, 3
        ),
    )


def provenance_caveats(draft: SurveyDraft) -> list[str]:
    """Report lines for every figure that is softer than a measurement.

    The scoring rules cannot tell an apportioned area from a laser-measured one,
    so this is the only place the distinction reaches the reader. Section 5 rule
    3 of the spec: a null is a finding, and so is a number you should not lean
    on.
    """
    findings: list[str] = []

    by_provenance: dict[str, list[str]] = {}
    for space in draft.spaces:
        if space.has_size and space.provenance in SOFT_PROVENANCE:
            name = fa.space_name(space.label, space.type)
            by_provenance.setdefault(space.provenance, []).append(name)

    wording = {
        "paced": "با قدم شمردن اندازه گرفته شده‌اند",
        "estimated": "تخمین چشمی‌اند",
        "apportioned": "از تقسیم متراژ آگهی حدس زده و سپس تأیید شده‌اند",
    }
    for provenance, names in sorted(by_provenance.items()):
        findings.append(
            f"ابعاد {fa.num(len(names))} فضا ({fa.join(names)}) "
            f"{wording.get(provenance, 'دقیق نیستند')}؛ خطای حدود ۱۰٪ دارند و "
            f"آستانه‌های مساحت را با احتیاط بخوانید."
        )

    unsized = [
        fa.space_name(s.label, s.type) for s in draft.spaces if not s.has_size
    ]
    if unsized:
        findings.append(
            f"{fa.num(len(unsized))} فضا ({fa.join(unsized)}) اصلاً اندازه‌گیری "
            f"نشده‌اند."
        )

    unchecked = [
        fa.space_name(s.label, s.type) for s in draft.spaces if not s.envelope_checked
    ]
    if unchecked:
        findings.append(
            f"برای {fa.num(len(unchecked))} فضا ({fa.join(unchecked)}) پرسش پنجره "
            f"پاسخ داده نشده، پس در ارزیابی نور طبیعی به حساب نیامده‌اند."
        )

    return findings
