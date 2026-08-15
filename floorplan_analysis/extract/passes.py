"""The extraction chain: preflight -> A -> crop refinement -> B -> C.

The spec calls for three separate model calls because asking for all of it at
once drops accuracy sharply. They are separate calls here, each with its own
narrow schema — but B and C are given A's id list as text, because they have to
refer to the same spaces A named. Only the vocabulary is shared, not the task.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from typing import Any

from .. import config
from ..ingest import Ingested, crop_region, image_block
from ..schemas import (
    IngestFinding,
    PassA,
    PassB,
    PassC,
    Preflight,
    SpaceInventory,
    SpaceRefinement,
)
from . import prompts
from .client import ExtractionClient


class PreflightRejection(Exception):
    """The image is not worth spending extraction tokens on."""

    def __init__(self, findings: list[IngestFinding]) -> None:
        self.findings = findings
        super().__init__("; ".join(f.message for f in findings))


def run_preflight(client: ExtractionClient, ingested: Ingested) -> Preflight:
    result = client.call(
        name="preflight",
        system=prompts.PREFLIGHT,
        content=[
            {"type": "text", "text": "Screen this image."},
            image_block(ingested.image),
        ],
        output_model=Preflight,
        role="preflight",
    )

    findings: list[IngestFinding] = []
    if not result.is_labelled_floor_plan:
        findings.append(
            IngestFinding(
                code="not_a_floor_plan",
                severity="reject",
                message=(
                    "not a labelled floor plan"
                    + (f": {result.notes}" if result.notes else "")
                ),
            )
        )
    elif result.visible_text_regions == "none":
        findings.append(
            IngestFinding(
                code="no_text_regions",
                severity="reject",
                message=(
                    "not a labelled floor plan: no readable room labels or "
                    "dimension text detected"
                ),
            )
        )
    if findings:
        raise PreflightRejection(findings)
    return result


def run_pass_a(client: ExtractionClient, ingested: Ingested) -> PassA:
    return client.call(
        name="pass_a_inventory",
        system=prompts.PASS_A,
        content=[
            {"type": "text", "text": "Transcribe the inventory for this floor plan."},
            image_block(ingested.image),
        ],
        output_model=PassA,
    )


def refine_spaces(
    client: ExtractionClient, ingested: Ingested, pass_a: PassA
) -> tuple[PassA, list[str]]:
    """Re-read each room from a 2x crop; keep whichever reading is more confident.

    Small dimension text is the single biggest accuracy lever, and it is the
    thing a full-page read is worst at. Returns the updated inventory plus a log
    of which spaces the crop pass actually improved.
    """
    if not pass_a.spaces:
        return pass_a, []

    def refine(space: SpaceInventory) -> tuple[str, SpaceRefinement | None]:
        crop = crop_region(ingested.image, space.bbox)
        if crop is None:
            return space.id, None
        try:
            result = client.call(
                name=f"pass_a_refine::{space.id}",
                system=prompts.PASS_A_REFINE,
                content=[
                    {
                        "type": "text",
                        "text": (
                            f"This crop is space {space.id}. Re-read its label, "
                            f"dimension string, and ceiling note."
                        ),
                    },
                    image_block(crop),
                ],
                output_model=SpaceRefinement,
            )
        except Exception:  # noqa: BLE001
            # One bad crop must not discard the other twelve refinements, or the
            # full-page inventory we already paid for.
            return space.id, None
        return space.id, result

    with ThreadPoolExecutor(max_workers=config.REFINE_WORKERS) as pool:
        results = dict(pool.map(refine, pass_a.spaces))

    improved: list[str] = []
    spaces: list[SpaceInventory] = []
    for space in pass_a.spaces:
        refinement = results.get(space.id)
        if refinement is not None and refinement.confidence > space.confidence:
            spaces.append(
                space.model_copy(
                    update={
                        "label_verbatim": refinement.label_verbatim,
                        "dimension_text": refinement.dimension_text,
                        "ceiling_note": refinement.ceiling_note,
                        "confidence": refinement.confidence,
                    }
                )
            )
            improved.append(space.id)
        else:
            spaces.append(space)

    return pass_a.model_copy(update={"spaces": spaces}), improved


def _inventory_context(pass_a: PassA) -> str:
    """Compact id vocabulary for passes B and C."""
    lines = [
        f"- {s.id}: {s.type}"
        + (f" ({s.label_verbatim!r})" if s.label_verbatim else " (no printed label)")
        for s in pass_a.spaces
    ]
    arrow = (
        "A north arrow was found on the drawing."
        if pass_a.plan.north_arrow_present
        else "No north arrow was found; treat the top of the image as north."
    )
    return "Spaces already identified on this plan:\n" + "\n".join(lines) + "\n\n" + arrow


def run_pass_b(client: ExtractionClient, ingested: Ingested, pass_a: PassA) -> PassB:
    return client.call(
        name="pass_b_topology",
        system=prompts.PASS_B,
        content=[
            {
                "type": "text",
                "text": _inventory_context(pass_a)
                + "\n\nRecord the circulation topology.",
            },
            image_block(ingested.image),
        ],
        output_model=PassB,
    )


def run_pass_c(client: ExtractionClient, ingested: Ingested, pass_a: PassA) -> PassC:
    return client.call(
        name="pass_c_envelope",
        system=prompts.PASS_C,
        content=[
            {
                "type": "text",
                "text": _inventory_context(pass_a)
                + "\n\nRecord the exterior envelope and fixtures for each space.",
            },
            image_block(ingested.image),
        ],
        output_model=PassC,
    )


def run_all(
    client: ExtractionClient, ingested: Ingested, on_progress: Any = None
) -> dict[str, Any]:
    """Full chain. Each artifact is returned as it is produced so a caller can
    cache incrementally and not re-pay for completed passes after a failure."""

    def note(msg: str) -> None:
        if on_progress:
            on_progress(msg)

    note("pre-flight screening")
    preflight = run_preflight(client, ingested)

    note("pass A: inventory")
    pass_a = run_pass_a(client, ingested)

    note(f"pass A: refining {len(pass_a.spaces)} room crops at 2x")
    pass_a, improved = refine_spaces(client, ingested, pass_a)
    if improved:
        note(f"pass A: crop pass improved {len(improved)} space(s): {', '.join(improved)}")

    note("pass B: topology")
    pass_b = run_pass_b(client, ingested, pass_a)

    note("pass C: envelope and fixtures")
    pass_c = run_pass_c(client, ingested, pass_a)

    return {
        "preflight": preflight,
        "pass_a": pass_a,
        "pass_b": pass_b,
        "pass_c": pass_c,
        "refined_space_ids": improved,
    }
