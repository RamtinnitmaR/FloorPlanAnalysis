"""What is still missing from a draft, and what it costs.

This is the reason the wizard is worth more than a form. A form tells you a
field is empty; this tells you that not knowing which bedroom is the master
means the privacy category will be dropped entirely — while the visitor is
still standing in the flat and can go and look.

Two layers, and they answer different questions:

  - **Structural gaps** read the draft directly. They are precise about what to
    go and do ("the bathroom — you did not say whether it has a window"), and
    they are what sends someone back into a room.
  - **Score gaps** compile and score the draft, then report which categories
    came out `insufficient_data`. They are the consequence, and they exist
    because a visitor should not have to know that seven signals feed privacy
    to understand that privacy just stopped being scored.

The score layer deliberately reuses the real scorer rather than reimplementing
the coverage arithmetic: `config.COVERAGE_GATE` moves, and a second copy of that
rule would quietly stop agreeing with the report the visitor eventually reads.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from .. import config, fa
from ..scoring.categories import score_all
from ..derive import build as build_context
from . import compile as compile_mod
from .model import SurveyDraft

Severity = Literal["blocker", "warning", "info"]

# Ranks a gap for display. Blockers first: they are the ones that make a whole
# section of the report disappear.
_ORDER: dict[str, int] = {"blocker": 0, "warning": 1, "info": 2}


@dataclass(frozen=True, slots=True)
class Gap:
    severity: Severity
    text: str
    # Which space to go back to, when the fix is in one particular room.
    space_id: str | None = None

    @property
    def marker(self) -> str:
        return {"blocker": "⛔", "warning": "⚠", "info": "ℹ"}[self.severity]


def _name(draft: SurveyDraft, space_id: str) -> str:
    space = draft.by_id(space_id)
    return fa.space_name(space.label, space.type) if space else space_id


# --- structural gaps ---------------------------------------------------------


def _master_gap(draft: SurveyDraft) -> list[Gap]:
    bedrooms = draft.of_type("bedroom")
    if not bedrooms:
        return []
    if any(b.is_master for b in bedrooms):
        return []
    if len(bedrooms) == 1:
        return []  # `_pick_master` has nothing to be ambiguous about
    # A printed area lets `derive._pick_master` fall back to the largest, so
    # this is only fatal when the bedrooms are also unmeasured.
    if all(b.has_size for b in bedrooms):
        return [
            Gap(
                "warning",
                "نگفته‌اید کدام اتاق خواب اصلی است. فعلاً بزرگ‌ترین اتاق خواب "
                "اصلی فرض می‌شود — اگر درست نیست، مشخصش کنید.",
            )
        ]
    return [
        Gap(
            "blocker",
            "نگفته‌اید کدام اتاق خواب اصلی (مستر) است و اتاق خواب‌ها هم اندازه "
            "ندارند تا از رویش حدس بزنیم. بدون این، کل بخش حریم خصوصی امتیاز "
            "نمی‌گیرد.",
        )
    ]


def _entry_gap(draft: SurveyDraft) -> list[Gap]:
    if draft.entry_id("front"):
        return []
    return [
        Gap(
            "blocker",
            "در ورودی اصلی مشخص نشده. چهار سنجه‌ی روانی پلان و حریم از همین‌جا "
            "شروع می‌شوند و بدون آن پاسخ نمی‌دهند.",
        )
    ]


def _size_gaps(draft: SurveyDraft) -> list[Gap]:
    if not draft.spaces:
        return []
    unsized = [s for s in draft.spaces if not s.has_size]
    if not unsized:
        return []

    coverage = 1.0 - len(unsized) / len(draft.spaces)
    severity: Severity = (
        "warning" if coverage < config.LOW_DIMENSION_COVERAGE_THRESHOLD else "info"
    )
    names = fa.join([_name(draft, s.id) for s in unsized])
    text = f"{fa.num(len(unsized))} فضا اندازه ندارند ({names})."
    if severity == "warning":
        needed = (
            int(config.LOW_DIMENSION_COVERAGE_THRESHOLD * len(draft.spaces))
            + 1
            - (len(draft.spaces) - len(unsized))
        )
        text += (
            f" زیر نصف، امتیاز بهره‌وری فضا سقف "
            f"{fa.num(config.LOW_DIMENSION_COVERAGE_CAP)} می‌خورد — دست‌کم "
            f"{fa.num(max(1, needed))} تای دیگر را قدم بزنید."
        )
    return [Gap(severity, text)]


def _bedroom_size_gap(draft: SurveyDraft) -> list[Gap]:
    """Bedroom areas drive three separate signals, so they are worth singling out."""
    bedrooms = draft.of_type("bedroom")
    unsized = [b for b in bedrooms if not b.has_size]
    if not bedrooms or not unsized:
        return []
    return [
        Gap(
            "warning",
            f"{fa.num(len(unsized))} اتاق خواب اندازه ندارند "
            f"({fa.join([_name(draft, b.id) for b in unsized])}). اندازه‌ی "
            f"اتاق خواب‌ها سه سنجه‌ی جدا را تغذیه می‌کند؛ ارزش قدم زدن دارد.",
            space_id=unsized[0].id,
        )
    ]


def _envelope_gaps(draft: SurveyDraft) -> list[Gap]:
    unchecked = [s for s in draft.spaces if not s.envelope_checked]
    if not unchecked:
        return []
    return [
        Gap(
            "warning",
            f"برای {fa.num(len(unchecked))} فضا نگفته‌اید پنجره دارد یا نه "
            f"({fa.join([_name(draft, s.id) for s in unchecked])}). یک نگاه "
            f"کافی است — «ندارد» هم خودش یک جواب است.",
            space_id=unchecked[0].id,
        )
    ]


def _connection_gaps(draft: SurveyDraft) -> list[Gap]:
    """Spaces nothing connects to. Every graph query about them returns unknown."""
    if len(draft.spaces) < 2:
        return []
    connected: set[str] = set()
    for connection in draft.connections:
        connected.add(connection.from_id)
        connected.add(connection.to_id)

    orphans = [s for s in draft.spaces if s.id not in connected]
    if not orphans:
        return []
    return [
        Gap(
            "warning",
            f"{fa.num(len(orphans))} فضا به هیچ فضای دیگری وصل نیستند "
            f"({fa.join([_name(draft, s.id) for s in orphans])}). یادتان رفته "
            f"بگویید از کجا به آن‌ها می‌رسید؟",
            space_id=orphans[0].id,
        )
    ]


def _north_gap(draft: SurveyDraft) -> list[Gap]:
    if draft.north_known:
        return []
    return [
        Gap(
            "info",
            "جهت شمال را مشخص نکرده‌اید، پس «واحد شمالی یا جنوبی» از روی حدس "
            "گزارش می‌شود. قطب‌نمای گوشی چند ثانیه کار دارد.",
        )
    ]


def _bare_draft_gaps(draft: SurveyDraft) -> list[Gap]:
    if not draft.spaces:
        return [Gap("blocker", "هنوز هیچ فضایی ثبت نشده است.")]
    return []


_STRUCTURAL = (
    _bare_draft_gaps,
    _master_gap,
    _entry_gap,
    _size_gaps,
    _bedroom_size_gap,
    _envelope_gaps,
    _connection_gaps,
    _north_gap,
)


# --- score-derived gaps ------------------------------------------------------


def _score_gaps(draft: SurveyDraft) -> list[Gap]:
    if not draft.spaces:
        return []

    pass_a, pass_b, pass_c = compile_mod.compile_all(draft)
    categories = score_all(build_context(pass_a, pass_b, pass_c))

    gaps: list[Gap] = []
    for category in categories:
        label = fa.CATEGORY.get(category.category, category.category)
        if category.status == "insufficient_data":
            gaps.append(
                Gap(
                    "blocker",
                    f"«{label}» امتیاز نمی‌گیرد: فقط {fa.pct(category.coverage)} "
                    f"از سنجه‌هایش پاسخ داده‌اند و حداقل لازم "
                    f"{fa.pct(config.COVERAGE_GATE)} است.",
                )
            )
        elif category.coverage < config.COVERAGE_GATE + 0.15:
            # Close enough to the gate that one more unanswered question tips it.
            gaps.append(
                Gap(
                    "warning",
                    f"«{label}» با پوشش {fa.pct(category.coverage)} به مرز حذف "
                    f"شدن نزدیک است.",
                )
            )
    return gaps


# --- public ------------------------------------------------------------------


def check(draft: SurveyDraft) -> list[Gap]:
    """Everything still missing, most consequential first."""
    gaps: list[Gap] = []
    for rule in _STRUCTURAL:
        gaps.extend(rule(draft))
    gaps.extend(_score_gaps(draft))
    return sorted(gaps, key=lambda g: _ORDER[g.severity])


def blockers(draft: SurveyDraft) -> list[Gap]:
    return [g for g in check(draft) if g.severity == "blocker"]


def render(gaps: list[Gap]) -> str:
    if not gaps:
        return "چیزی جا نمانده. برداشت کامل است."
    return "\n".join(f"  {gap.marker} {gap.text}" for gap in gaps)
