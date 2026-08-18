"""Spec section 4: re-score the same five categories against a household profile.

Two things are kept deliberately separate:

  - the *fit score*, a weighted mean of the same five category scores. It uses
    no new evidence, so it cannot legitimately diverge far from the general
    score. When it does, that is a rule conflict and is reported as one.
  - the *sub-scores*, each its own 0-100 rule set, surfaced only when the
    profile flag that owns it is on.

Each sub-score is normalised against the range its own rules can actually reach,
rather than starting from a fixed base. That matters for the priority ordering:
with a fixed base, a rule set whose bonuses cannot reach 100 always looks like a
problem, and a plan with nothing wrong on that axis outranks a plan with a real
fault somewhere else.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .. import config, fa
from ..derive import PlanContext
from ..schemas import CategoryScore, HouseholdFit, PriorityFinding, Profile, SubScore
from .overall import band_for
from .signals import serving_path

CATEGORY_ORDER = (
    "natural_light", "space_efficiency", "privacy", "layout_flow", "adaptability",
)

# Spec section 4 weight table. Active flags multiply together.
#
# `guests_often` is the Iranian addition: a household that receives guests
# weekly leans on حریم and on how the plan flows, but not on the same axes as an
# overnight host. It is deliberately milder than the other flags because it
# combines with `hosts_often`, and the pair must not multiply their way past the
# divergence guard below.
FLAG_WEIGHTS: dict[str, tuple[float, float, float, float, float]] = {
    "default": (1.0, 1.0, 1.0, 1.0, 1.0),
    "children_present": (0.8, 1.2, 1.0, 1.3, 1.1),
    "wfh_always": (1.3, 1.0, 1.4, 0.9, 1.2),
    "hosts_often": (0.9, 1.1, 1.2, 1.3, 1.2),
    "guests_often": (1.0, 1.0, 1.15, 1.15, 1.0),
    "step_free_required": (0.8, 1.0, 0.8, 1.5, 1.0),
}

# Which category's weight ranks a given sub-score in the priority list.
SUBSCORE_CATEGORY = {
    "child_safety": "layout_flow",
    "work_from_home": "adaptability",
    "kitchen_and_daily_meals": "layout_flow",
    "guest_capacity": "adaptability",
    "guest_hosting": "privacy",
    "step_free_access": "layout_flow",
}

# Profile-specific findings outrank general ones at equal gap: the household
# said this axis matters to them.
SUBSCORE_SEVERITY = 1.25
CATEGORY_SEVERITY = 1.0

STEP_FREE_CAVEAT = (
    "عرض درها و شعاع گردش از روی نقشه قابل تأیید نیست؛ آن را در محل یا با سازنده "
    "بررسی کنید."
)
PRIVACY_CAVEAT = (
    "حریم صوتی از روی نقشه قابل ارزیابی نیست؛ عملکرد آن به جنس در و دیوار "
    "بستگی دارد."
)


def active_flags(profile: Profile) -> list[str]:
    flags = []
    if profile.children:
        flags.append("children_present")
    if profile.works_from_home == "always":
        flags.append("wfh_always")
    if profile.hosts_overnight == "often":
        flags.append("hosts_often")
    if profile.hosts_guests == "often":
        flags.append("guests_often")
    if profile.step_free_required:
        flags.append("step_free_required")
    return flags


def weights_for(profile: Profile) -> dict[str, float]:
    weights = dict(zip(CATEGORY_ORDER, FLAG_WEIGHTS["default"], strict=True))
    for flag in active_flags(profile):
        for name, factor in zip(CATEGORY_ORDER, FLAG_WEIGHTS[flag], strict=True):
            weights[name] *= factor
    return {k: round(v, 4) for k, v in weights.items()}


# --- Sub-score scaffolding ---------------------------------------------------


@dataclass
class Rules:
    """Accumulates a sub-score's deltas alongside the range they can span.

    `best` and `worst` are the totals this rule set could reach on this plan, so
    the resulting score uses the full 0-100 range rather than an arbitrary base.
    """

    name: str
    points: float = 0.0
    best: float = 0.0
    worst: float = 0.0
    findings: list[str] = field(default_factory=list)
    concerns: list[str] = field(default_factory=list)
    caveats: list[str] = field(default_factory=list)

    def bonus(self, amount: float, earned: bool, good: str, bad: str | None = None) -> None:
        self.best += amount
        if earned:
            self.points += amount
            self.findings.append(good)
        elif bad:
            self.concerns.append(bad)

    def penalty(self, amount: float, incurred: bool, bad: str, count: int = 1) -> None:
        self.worst -= amount * max(1, count)
        if incurred:
            self.points -= amount * count
            self.concerns.append(bad)

    def note(self, caveat: str) -> None:
        self.caveats.append(caveat)

    def build(self) -> SubScore:
        span = self.best - self.worst
        score = 50.0 if span <= 0 else 100.0 * (self.points - self.worst) / span
        return SubScore(
            name=self.name,
            score=round(max(0.0, min(100.0, score)), 1),
            findings=self.findings + self.concerns,
            concerns=self.concerns,
            caveats=self.caveats,
        )


# --- Sub-scores --------------------------------------------------------------


def _child_safety(ctx: PlanContext, profile: Profile) -> SubScore | None:
    if not any(c.age_band == "0-8" for c in profile.children):
        return None

    rules = Rules("child_safety")
    stairs = ctx.pass_b.stairs
    rules.penalty(
        20, bool(stairs),
        f"{fa.num(len(stairs))} رشته پله در این طبقه — هرکدام به حفاظ کودک نیاز دارد.",
    )

    level_changes = ctx.pass_b.level_changes
    rules.penalty(
        10, bool(level_changes),
        f"{fa.num(len(level_changes))} اختلاف سطح روی پلان ترسیم شده است.",
        count=len(level_changes) or 1,
    )
    if level_changes:
        rules.note(
            "اینکه اختلاف سطح حفاظ دارد یا نه از روی نقشه خوانده نمی‌شود؛ در محل بررسی کنید."
        )

    outdoor = [s for s in ctx.derived.spaces if s.type in {"terrace", "porch", "balcony"}]
    elevated = [
        lc for lc in level_changes
        if any(w in lc.location.lower() for w in ("terrace", "deck", "porch", "balcony"))
    ]
    rules.penalty(
        10, bool(outdoor and elevated),
        "فضای باز روی اختلاف سطح قرار دارد؛ ارتفاع جان‌پناه آن را بررسی کنید.",
    )
    if outdoor and not elevated:
        rules.note("بررسی کنید بالکن یا تراس مرتفع است و چطور محصور شده است.")

    master = ctx.derived.master_id
    far = (
        [b for b in ctx.derived.bedroom_ids
         if b != master and (ctx.graph.distance(master, b) or 0) >= 4]
        if master else []
    )
    rules.penalty(
        8, bool(far),
        "اتاق کودک از اتاق خواب اصلی خیلی دور می‌افتد.",
    )

    if not rules.concerns:
        rules.findings.append("در این طبقه چیزی که برای کودک خردسال خطر باشد دیده نمی‌شود.")
    return rules.build()


def _work_from_home(ctx: PlanContext, profile: Profile) -> SubScore | None:
    if profile.works_from_home == "never":
        return None

    rules = Rules("work_from_home")
    candidates = [ctx.by_id[i] for i in ctx.derived.convertible_room_ids if i in ctx.by_id]
    with_window = [c for c in candidates if c.exterior_opening_count > 0]

    # Spec ladder: +25 with a window, +10 without, -20 for no candidate at all.
    rules.best += 25
    rules.worst -= 20
    if with_window:
        rules.points += 25
        rules.findings.append(
            f"{fa.num(len(with_window))} فضا هم در دارد هم پنجره و می‌تواند میز کار را جا بدهد."
        )
    elif candidates:
        rules.points += 10
        rules.findings.append("فضایی برای میز کار هست، اما بازشوی بیرونی ندارد.")
        rules.concerns.append(
            "تنها گزینه‌ی فضای کار بازشوی بیرونی ندارد و اتاق کار بدون پنجره می‌شود."
        )
    else:
        rules.points -= 20
        rules.concerns.append("هیچ فضایی گزینه‌ی آماده‌ای برای کار کردن نیست.")

    exterior_only = [
        c.id for c in candidates
        if (n := ctx.graph.neighbours(c.id))
        and all(kinds == {"exterior_door"} for kinds in n.values())
    ]
    rules.penalty(
        15, bool(exterior_only),
        "بهترین گزینه‌ی فضای کار فقط از در بیرونی قابل دسترسی است.",
    )
    rules.note(
        "تأمین برق و شبکه در فضای کار موردنظر را با سازنده بررسی کنید."
    )
    return rules.build()


def _kitchen(ctx: PlanContext, profile: Profile) -> SubScore | None:
    if profile.cooking != "daily":
        return None

    kitchens = ctx.spaces_of_type("kitchen")
    if not kitchens:
        rules = Rules("kitchen_and_daily_meals", best=1.0, worst=-1.0, points=-1.0)
        rules.concerns.append("در این طبقه آشپزخانه‌ای ترسیم نشده است.")
        return rules.build()

    rules = Rules("kitchen_and_daily_meals")
    kitchen = kitchens[0]

    area = kitchen.dimension.area_sqm
    if area is None:
        rules.note(
            "آشپزخانه ابعاد چاپ‌شده ندارد؛ مساحت آن را با نقشه بررسی کنید."
        )
    else:
        rules.bonus(
            10, area >= 12.0,
            "آشپزخانه برای پخت‌وپز روزانه اندازه‌ی کافی دارد.",
            "آشپزخانه برای پخت‌وپز روزانه تنگ است.",
        )

    rules.bonus(8, "island" in kitchen.fixtures, "آشپزخانه جزیره دارد.")
    # انباری هم مثل آبدارخانه جای ذخیره‌ی آذوقه است؛ در خانه‌ی ایرانی بیشتر
    # انباری است تا pantry.
    rules.bonus(
        10, bool(ctx.spaces_of_type("pantry", "storage")),
        "آبدارخانه یا انباری اختصاصی وجود دارد.",
        "آبدارخانه یا انباری اختصاصی وجود ندارد.",
    )

    dining_ids = {d.id for d in ctx.spaces_of_type("dining")}
    open_to_dining = any(
        ctx.graph.kinds_between(kitchen.id, d) & {"open_boundary", "cased_opening"}
        for d in dining_ids
    )
    rules.bonus(
        8, open_to_dining,
        "آشپزخانه مستقیماً به فضای ناهارخوری باز می‌شود.",
        "آشپزخانه با دیوار از ناهارخوری جدا شده است." if dining_ids else None,
    )

    windowless = kitchen.exterior_opening_count == 0
    rules.penalty(12, windowless, "آشپزخانه بازشوی بیرونی ندارد.")
    if windowless:
        rules.note("برای آشپزخانه‌ی بدون پنجره، تهویه‌ی مکانیکی را بررسی کنید.")
    return rules.build()


def _guest_capacity(ctx: PlanContext, profile: Profile) -> SubScore | None:
    if profile.hosts_overnight != "often":
        return None

    rules = Rules("guest_capacity")
    master = ctx.derived.master_id
    # The household occupies the primary bedroom plus one per child; anything
    # left over is available to a guest.
    non_master = [b for b in ctx.derived.bedroom_ids if b != master]
    spare_ids = non_master[len(profile.children):]

    rules.bonus(
        20, bool(spare_ids),
        f"{fa.num(len(spare_ids))} اتاق خواب بیش از نیاز خود خانوار وجود دارد.",
        "پس از تأمین نیاز خود خانوار، اتاق خواب اضافی نمی‌ماند.",
    )
    # سرویس بهداشتی مجزا هم برای مهمانِ شب‌مان کار راه‌انداز است.
    second_wc = len(ctx.derived.bathroom_ids) + len(ctx.derived.toilet_ids) >= 2
    rules.bonus(
        15, second_wc,
        "سرویس دومی در اختیار مهمان هست.",
        "مهمان باید از تنها سرویس خانوار استفاده کند.",
    )
    if second_wc:
        rules.note(
            "اینکه سرویس دوم حمام کامل است یا فقط توالت، از روی نقشه قطعی نیست؛ "
            "تجهیزات آن را بررسی کنید."
        )

    opposite = [
        s for s in spare_ids
        if master and ctx.graph.passes_through_social(master, s, ctx.zone_of) is True
    ]
    rules.bonus(
        8, bool(opposite),
        "اتاق خواب اضافی در جبهه‌ی مقابل اتاق خواب اصلی است.",
        "اتاق خواب اضافی راهروی مشترکی با اتاق خواب اصلی دارد."
        if spare_ids else None,
    )
    rules.note(PRIVACY_CAVEAT)
    return rules.build()


def _guest_hosting(ctx: PlanContext, profile: Profile) -> SubScore | None:
    """مهمان‌داری: خانواده‌ای که هفتگی مهمان دارد چه چیزی از پلان می‌خواهد.

    این زیرامتیاز از «ظرفیت مهمان شب‌مان» جداست. مهمانِ یک عصر جمعه اتاق خواب
    نمی‌خواهد؛ پذیرایی‌ای می‌خواهد که جمع را جا بدهد، سرویسی که بدون رد شدن از
    اتاق خواب‌ها در دسترس باشد، و آشپزخانه‌ای که بشود از آن پذیرایی کرد.
    """
    if profile.hosts_guests != "often":
        return None

    rules = Rules("guest_hosting")
    receptions = ctx.spaces_of_type("reception")
    livings = ctx.spaces_of_type("living")
    rooms = receptions or livings

    rules.bonus(
        15, bool(receptions),
        "پذیرایی مستقل از نشیمن ترسیم شده است.",
        "پذیرایی مستقلی ترسیم نشده و مهمان در نشیمن خانواده می‌نشیند."
        if livings else "هیچ فضای جمعی‌ای برای پذیرایی از مهمان ترسیم نشده است.",
    )

    if not rooms:
        rules.points -= 10
        rules.worst -= 10
        return rules.build()

    areas = [r.dimension.area_sqm for r in rooms if r.dimension.area_sqm is not None]
    if not areas:
        rules.note("فضای پذیرایی ابعاد چاپ‌شده ندارد؛ مساحت آن را با نقشه بررسی کنید.")
    else:
        rules.bonus(
            10, max(areas) >= 20.0,
            "فضای پذیرایی برای نشستن یک جمع اندازه‌ی کافی دارد.",
            "فضای پذیرایی برای نشستن یک جمع کوچک است.",
        )

    # سرویس مهمان: از پذیرایی، بدون عبور از اتاق خواب.
    bedroom_ids = set(ctx.derived.bedroom_ids)
    wcs = ctx.spaces_of_type("toilet", "bathroom")
    guest_wc = any(
        ctx.graph.shortest_path(room.id, wc.id, exclude=bedroom_ids) is not None
        for room in rooms
        for wc in wcs
        if wc.id != room.id
    )
    rules.bonus(
        12, guest_wc,
        "سرویس بهداشتی بدون عبور از اتاق خواب‌ها در دسترس مهمان است.",
        "مهمان برای رسیدن به سرویس باید از اتاق خواب‌ها رد شود."
        if wcs else "سرویس بهداشتی‌ای در این طبقه ترسیم نشده است.",
    )

    # پذیرایی کردن: آشپزخانه باید نزدیک باشد و مسیرش از فضای خصوصی نگذرد.
    # همان قاعده‌ی سیگنالِ روانی پلان، تا این دو با هم اختلاف نگویند.
    kitchens = ctx.spaces_of_type("kitchen")
    route = serving_path(ctx)
    servable = bool(
        route and not route.crosses_private and (route.hops <= 2 or route.fully_open)
    )
    rules.bonus(
        10, servable,
        "آشپزخانه در دسترس مستقیم فضای پذیرایی است.",
        "پذیرایی کردن از آشپزخانه مسیر درازی دارد یا از فضای خصوصی می‌گذرد."
        if kitchens else "آشپزخانه‌ای در این طبقه ترسیم نشده است.",
    )

    entry = ctx.entry_space_id("front")
    crosses_private = False
    if entry:
        for room in rooms:
            path = ctx.graph.shortest_path(entry, room.id)
            if path and any(
                ctx.by_id.get(n) and ctx.by_id[n].zone == "private" for n in path[1:-1]
            ):
                crosses_private = True
    rules.penalty(
        15, crosses_private,
        "مهمان از در ورودی تا پذیرایی از فضای خصوصی خانه عبور می‌کند.",
    )
    rules.note(PRIVACY_CAVEAT)
    return rules.build()


def _step_free(ctx: PlanContext, profile: Profile) -> SubScore | None:
    if not (profile.step_free_required or profile.aging_in_place):
        return None

    rules = Rules("step_free_access")
    rules.note(STEP_FREE_CAVEAT)

    stairs = list(ctx.pass_b.stairs)
    rules.penalty(25, bool(stairs), f"{fa.num(len(stairs))} رشته پله‌ی داخلی در این طبقه.")
    rules.bonus(15, not stairs, "همه‌ی فضاهای اصلیِ نشان‌داده‌شده در یک تراز هستند.")

    stepped = [
        lc for lc in ctx.pass_b.level_changes
        if any(w in lc.location.lower()
               for w in ("entry", "entrance", "porch", "door", "stoop",
                         "ورودی", "درگاه", "هشتی", "ایوان"))
    ]
    rules.penalty(
        10, bool(stepped),
        f"{fa.num(len(stepped))} نقطه‌ی ورودی اختلاف سطح دارد.",
        count=len(stepped) or 1,
    )
    return rules.build()


SUBSCORE_BUILDERS = (
    _child_safety, _work_from_home, _kitchen, _guest_capacity, _guest_hosting, _step_free,
)


# --- Fit score and priorities ------------------------------------------------


def _priorities(
    categories: list[CategoryScore],
    sub_scores: list[SubScore],
    weights: dict[str, float],
) -> list[PriorityFinding]:
    """Rank by (category weight) x (100 - score) x severity. Top 3."""
    ranked: list[tuple[float, str, str]] = []

    for category in categories:
        if category.score is None:
            continue
        gap = 100.0 - category.score
        priority = weights.get(category.category, 1.0) * gap * CATEGORY_SEVERITY
        worst = min(
            (s for s in category.signals if s.resolved and s.delta < 0),
            key=lambda s: s.delta,
            default=None,
        )
        label = fa.CATEGORY.get(category.category, category.category)
        text = (
            f"{label}: {worst.note}"
            if worst and worst.note
            else f"{label}: امتیاز {fa.num(category.score)} بدون ایراد مشخص"
        )
        ranked.append((priority, category.category, text))

    for sub in sub_scores:
        gap = 100.0 - sub.score
        weight = weights.get(SUBSCORE_CATEGORY.get(sub.name, "layout_flow"), 1.0)
        priority = weight * gap * SUBSCORE_SEVERITY
        # Priorities describe what is wrong. A sub-score's first *finding* may
        # well be good news, so only a concern is eligible here.
        label = fa.SUBSCORE.get(sub.name, sub.name)
        text = (
            f"{label}: {sub.concerns[0]}"
            if sub.concerns
            else f"{label}: امتیاز {fa.num(sub.score)} بدون ایراد مشخص"
        )
        ranked.append((priority, sub.name, text))

    ranked.sort(key=lambda item: item[0], reverse=True)
    return [
        PriorityFinding(rank=i + 1, source=source, priority=round(priority, 2), text=text)
        for i, (priority, source, text) in enumerate(ranked[:3])
    ]


def evaluate(
    ctx: PlanContext,
    categories: list[CategoryScore],
    profile: Profile,
    general_score: float | None,
) -> HouseholdFit:
    weights = weights_for(profile)
    sub_scores = [
        sub for sub in (builder(ctx, profile) for builder in SUBSCORE_BUILDERS) if sub
    ]

    scored = [c for c in categories if c.score is not None]
    if not scored:
        return HouseholdFit(
            score=None, band=None, weights=weights, sub_scores=sub_scores,
            priorities=_priorities(categories, sub_scores, weights), rule_conflict=None,
        )

    weight_sum = sum(weights.get(c.category, 1.0) for c in scored)
    fit = sum((c.score or 0.0) * weights.get(c.category, 1.0) for c in scored) / weight_sum

    conflict = None
    if general_score is not None:
        divergence = fit - general_score
        if abs(divergence) > config.MAX_FIT_DIVERGENCE:
            # The fit score reuses the same five category scores, so it cannot
            # legitimately land this far from the general score. Clamp and say so.
            direction = "بالاتر از" if divergence > 0 else "پایین‌تر از"
            heaviest = max(scored, key=lambda c: weights.get(c.category, 1.0))
            conflict = (
                f"امتیاز وزن‌دار تناسب {fa.num(round(fit, 1))} شد، یعنی "
                f"{fa.num(abs(round(divergence, 1)))} واحد {direction} امتیاز عمومی "
                f"{fa.num(general_score)}. این از رواداری {fa.num(config.MAX_FIT_DIVERGENCE)} واحدی "
                f"بیشتر است و نشانه‌ی تعارض قاعده است نه یک یافته — سنگین‌ترین وزن روی "
                f"{fa.CATEGORY.get(heaviest.category, heaviest.category)} نشسته است. "
                f"امتیاز تناسب به سقف رواداری محدود شد."
            )
            fit = general_score + config.MAX_FIT_DIVERGENCE * (1 if divergence > 0 else -1)

    fit = round(fit, 1)
    return HouseholdFit(
        score=fit,
        band=band_for(fit),
        weights=weights,
        sub_scores=sub_scores,
        priorities=_priorities(categories, sub_scores, weights),
        rule_conflict=conflict,
    )
