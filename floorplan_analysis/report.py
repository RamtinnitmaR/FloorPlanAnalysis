"""Report assembly, including the null findings.

Section 5 rule 3: a null is a finding. Every gap the extraction left is turned
into an explicit line here, so the narrative model has them in its payload and
the reader sees them even if the narrative drops one.
"""

from __future__ import annotations

from .derive import PlanContext
from .schemas import (
    CategoryScore,
    HouseholdFit,
    ImageMeta,
    IngestFinding,
    OverallScore,
    Report,
    RunMeta,
)


def orientation_assumption(north_arrow_present: bool) -> str:
    if north_arrow_present:
        return "A north arrow was found on the drawing; wall orientations follow it."
    return (
        "No north arrow was found. Wall orientations are relative to the image, "
        "with the top of the sheet taken as north. This is an assumption about "
        "the drawing, not a statement about how the building sits on its site."
    )


def collect_null_findings(
    ctx: PlanContext,
    categories: list[CategoryScore],
    ingest_findings: list[IngestFinding],
) -> list[str]:
    plan = ctx.pass_a.plan
    findings: list[str] = []

    for warning in ingest_findings:
        findings.append(warning.message)

    if plan.stated_total_area.text is None:
        findings.append(
            "No total floor area is printed on the drawing. Any area figure quoted "
            "elsewhere should be confirmed against the plan."
        )
    if not plan.north_arrow_present:
        findings.append(
            "No north arrow appears on the drawing, so orientation is assumed from "
            "the image. Confirm the building's true orientation before relying on "
            "any daylight conclusion."
        )
    if not plan.printed_overall_dimensions:
        findings.append("No overall dimensions are printed on the sheet edges.")
    if plan.label_legibility == "low":
        findings.append(
            "Room labels and dimension text render poorly at this resolution, so "
            "some rooms may be mis-typed or missing a dimension."
        )

    unlabelled = [s.id for s in ctx.derived.spaces if s.label_verbatim is None]
    if unlabelled:
        findings.append(
            f"{len(unlabelled)} space(s) carry no printed label "
            f"({', '.join(unlabelled)}); their use is unidentified."
        )

    undimensioned = [
        s for s in ctx.derived.spaces if s.dimension.source == "absent"
    ]
    if undimensioned:
        names = ", ".join((s.label_verbatim or s.id) for s in undimensioned)
        findings.append(
            f"{len(undimensioned)} space(s) carry no readable printed dimension "
            f"({names}); their areas cannot be computed from the drawing."
        )

    if not ctx.pass_b.openings:
        findings.append(
            "No openings were extracted, so no circulation, privacy, or flow "
            "conclusion can be drawn from this plan."
        )
    if not ctx.pass_c.spaces:
        findings.append(
            "No exterior envelope data was extracted, so daylight and aspect "
            "cannot be assessed."
        )

    for reason in ctx.derived.null_reasons.values():
        findings.append(f"Derived value unavailable: {reason}.")

    for category in categories:
        if category.status == "insufficient_data":
            unresolved = [s.name for s in category.signals if not s.resolved]
            findings.append(
                f"{category.category.replace('_', ' ').title()} returned no score: "
                f"only {round(category.coverage * 100)}% of its signals resolved "
                f"(missing: {', '.join(unresolved)})."
            )

    return findings


def assemble(
    *,
    ctx: PlanContext,
    image: ImageMeta,
    ingest_findings: list[IngestFinding],
    categories: list[CategoryScore],
    overall: OverallScore,
    household_fit: HouseholdFit | None,
    null_findings: list[str],
    narrative: str | None,
    narrative_validation: dict | None,
    meta: RunMeta,
) -> Report:
    return Report(
        sha256=image.sha256,
        image=image,
        ingest_findings=ingest_findings,
        plan=ctx.pass_a.plan,
        derived=ctx.derived,
        categories=categories,
        overall=overall,
        household_fit=household_fit,
        null_findings=null_findings,
        narrative=narrative,
        narrative_validation=narrative_validation,
        meta=meta,
    )
