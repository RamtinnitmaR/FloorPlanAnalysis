"""Report assembly, including the null findings.

Section 5 rule 3: a null is a finding. Every gap the extraction left is turned
into an explicit line here, so the narrative model has them in its payload and
the reader sees them even if the narrative drops one.
"""

from __future__ import annotations

from . import fa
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
        return "فلش شمال روی نقشه پیدا شد؛ جهت دیوارها بر همان اساس است."
    return (
        "فلش شمال روی نقشه نبود. جهت دیوارها نسبت به خود تصویر سنجیده شده و بالای "
        "برگه شمال فرض شده است. این فرضی درباره‌ی نقشه است، نه حکمی درباره‌ی جهت "
        "واقعی ساختمان روی زمین — شمالی یا جنوبی بودن واحد و جهت قبله را باید جدا "
        "بررسی کنید."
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
            "متراژ کل روی نقشه چاپ نشده است. هر عدد متراژی که جای دیگری اعلام شده "
            "باید با خود نقشه تطبیق داده شود."
        )
    if not plan.north_arrow_present:
        findings.append(
            "فلش شمال روی نقشه نیست، پس جهت‌ها از روی خود تصویر فرض شده‌اند. پیش از "
            "تکیه بر هر نتیجه‌ای درباره‌ی نور و جهت آفتاب، جهت واقعی ساختمان را "
            "بررسی کنید."
        )
    if not plan.printed_overall_dimensions:
        findings.append("ابعاد کلی روی لبه‌های برگه چاپ نشده است.")
    if plan.label_legibility == "low":
        findings.append(
            "برچسب فضاها و متن ابعاد در این کیفیت تصویر بد خوانده می‌شود، پس ممکن "
            "است نوع بعضی فضاها اشتباه یا ابعادشان جا افتاده باشد."
        )

    unlabelled = [s.id for s in ctx.derived.spaces if s.label_verbatim is None]
    if unlabelled:
        findings.append(
            f"{fa.num(len(unlabelled))} فضا برچسب چاپ‌شده ندارند "
            f"({fa.join(unlabelled)})؛ کاربری‌شان مشخص نیست."
        )

    undimensioned = [
        s for s in ctx.derived.spaces if s.dimension.source == "absent"
    ]
    if undimensioned:
        names = fa.join([fa.space_name(s.label_verbatim, s.type) for s in undimensioned])
        findings.append(
            f"{fa.num(len(undimensioned))} فضا ابعاد چاپ‌شده‌ی خوانا ندارند "
            f"({names})؛ مساحت‌شان از روی نقشه قابل محاسبه نیست."
        )

    if not ctx.pass_b.openings:
        findings.append(
            "هیچ بازشویی استخراج نشد، پس درباره‌ی دسترسی، حریم و روانی پلان نمی‌توان "
            "نتیجه‌ای گرفت."
        )
    if not ctx.pass_c.spaces:
        findings.append(
            "داده‌ای از پوسته‌ی بیرونی استخراج نشد، پس نور طبیعی و جبهه‌بندی قابل "
            "ارزیابی نیست."
        )

    for reason in ctx.derived.null_reasons.values():
        findings.append(f"مقدار مشتق‌شده در دسترس نیست: {reason}.")

    for category in categories:
        if category.status == "insufficient_data":
            unresolved = [s.name for s in category.signals if not s.resolved]
            findings.append(
                f"«{fa.CATEGORY.get(category.category, category.category)}» امتیاز نگرفت: "
                f"تنها {fa.pct(category.coverage)} از سیگنال‌هایش پاسخ دادند "
                f"(بی‌پاسخ: {', '.join(unresolved)})."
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
