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

from .. import config
from ..derive import PlanContext
from ..schemas import CategoryScore, HouseholdFit, PriorityFinding, Profile, SubScore
from .overall import band_for

CATEGORY_ORDER = (
    "natural_light", "space_efficiency", "privacy", "layout_flow", "adaptability",
)

# Spec section 4 weight table. Active flags multiply together.
FLAG_WEIGHTS: dict[str, tuple[float, float, float, float, float]] = {
    "default": (1.0, 1.0, 1.0, 1.0, 1.0),
    "children_present": (0.8, 1.2, 1.0, 1.3, 1.1),
    "wfh_always": (1.3, 1.0, 1.4, 0.9, 1.2),
    "hosts_often": (0.9, 1.1, 1.2, 1.3, 1.2),
    "step_free_required": (0.8, 1.0, 0.8, 1.5, 1.0),
}

# Which category's weight ranks a given sub-score in the priority list.
SUBSCORE_CATEGORY = {
    "child_safety": "layout_flow",
    "work_from_home": "adaptability",
    "kitchen_and_daily_meals": "layout_flow",
    "guest_capacity": "adaptability",
    "step_free_access": "layout_flow",
}

# Profile-specific findings outrank general ones at equal gap: the household
# said this axis matters to them.
SUBSCORE_SEVERITY = 1.25
CATEGORY_SEVERITY = 1.0

STEP_FREE_CAVEAT = (
    "Door widths and turning clearances cannot be verified from a drawing; "
    "confirm them on site or with the builder."
)
PRIVACY_CAVEAT = (
    "Acoustic privacy is not assessable from a drawing; performance depends on "
    "door and wall construction."
)


def active_flags(profile: Profile) -> list[str]:
    flags = []
    if profile.children:
        flags.append("children_present")
    if profile.works_from_home == "always":
        flags.append("wfh_always")
    if profile.hosts_overnight == "often":
        flags.append("hosts_often")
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
        f"{len(stairs)} stair run(s) on this level — a gate will be needed at each.",
    )

    level_changes = ctx.pass_b.level_changes
    rules.penalty(
        10, bool(level_changes),
        f"{len(level_changes)} level change(s) drawn on the plan.",
        count=len(level_changes) or 1,
    )
    if level_changes:
        rules.note(
            "Whether a level change is guarded cannot be read from a plan; verify on site."
        )

    outdoor = [s for s in ctx.derived.spaces if s.type in {"terrace", "porch"}]
    elevated = [
        lc for lc in level_changes
        if any(w in lc.location.lower() for w in ("terrace", "deck", "porch", "balcony"))
    ]
    rules.penalty(
        10, bool(outdoor and elevated),
        "An outdoor space sits at a level change; confirm its balustrade height.",
    )
    if outdoor and not elevated:
        rules.note("Confirm whether the outdoor space is elevated and how it is enclosed.")

    master = ctx.derived.master_id
    far = (
        [b for b in ctx.derived.bedroom_ids
         if b != master and (ctx.graph.distance(master, b) or 0) >= 4]
        if master else []
    )
    rules.penalty(
        8, bool(far),
        "A child's bedroom would sit a long way from the primary bedroom.",
    )

    if not rules.concerns:
        rules.findings.append("Nothing on this level reads as a hazard for a young child.")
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
            f"{len(with_window)} room(s) could take a desk with a door and a window."
        )
    elif candidates:
        rules.points += 10
        rules.findings.append("A room could take a desk, but it has no exterior opening.")
        rules.concerns.append(
            "The only work-space candidate has no exterior opening, so it would be a "
            "windowless office."
        )
    else:
        rules.points -= 20
        rules.concerns.append("No room is a ready candidate for a work space.")

    exterior_only = [
        c.id for c in candidates
        if (n := ctx.graph.neighbours(c.id))
        and all(kinds == {"exterior_door"} for kinds in n.values())
    ]
    rules.penalty(
        15, bool(exterior_only),
        "The best work-space candidate is only reachable through an exterior door.",
    )
    rules.note(
        "Confirm power and data provision in the intended work space with the builder."
    )
    return rules.build()


def _kitchen(ctx: PlanContext, profile: Profile) -> SubScore | None:
    if profile.cooking != "daily":
        return None

    kitchens = ctx.spaces_of_type("kitchen")
    if not kitchens:
        rules = Rules("kitchen_and_daily_meals", best=1.0, worst=-1.0, points=-1.0)
        rules.concerns.append("No kitchen is drawn on this level.")
        return rules.build()

    rules = Rules("kitchen_and_daily_meals")
    kitchen = kitchens[0]

    area = kitchen.dimension.area_sqm
    if area is None:
        rules.note(
            "The kitchen carries no printed dimension; confirm its area against the plan."
        )
    else:
        rules.bonus(
            10, area >= 12.0,
            "The kitchen is large enough for daily cooking.",
            "The kitchen is tight for daily cooking.",
        )

    rules.bonus(8, "island" in kitchen.fixtures, "The kitchen has an island.")
    rules.bonus(
        10, bool(ctx.spaces_of_type("pantry")),
        "There is a dedicated pantry.",
        "There is no dedicated pantry.",
    )

    dining_ids = {d.id for d in ctx.spaces_of_type("dining")}
    open_to_dining = any(
        ctx.graph.kinds_between(kitchen.id, d) & {"open_boundary", "cased_opening"}
        for d in dining_ids
    )
    rules.bonus(
        8, open_to_dining,
        "The kitchen opens directly to the dining area.",
        "The kitchen is walled off from the dining area." if dining_ids else None,
    )

    windowless = kitchen.exterior_opening_count == 0
    rules.penalty(12, windowless, "The kitchen has no exterior opening.")
    if windowless:
        rules.note("Confirm mechanical extraction for a kitchen with no window.")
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
        f"{len(spare_ids)} bedroom(s) beyond the household's own needs.",
        "No spare bedroom once the household's own needs are met.",
    )
    rules.bonus(
        15, len(ctx.derived.bathroom_ids) >= 2,
        "A second bathroom is available to guests.",
        "Guests would share the household's only bathroom.",
    )
    if len(ctx.derived.bathroom_ids) >= 2:
        rules.note(
            "Whether the second bathroom is a full bath cannot be confirmed from the "
            "plan; verify its fixtures."
        )

    opposite = [
        s for s in spare_ids
        if master and ctx.graph.passes_through_social(master, s, ctx.zone_of) is True
    ]
    rules.bonus(
        8, bool(opposite),
        "A spare bedroom sits in the opposite wing from the primary bedroom.",
        "The spare bedroom shares circulation with the primary bedroom."
        if spare_ids else None,
    )
    rules.note(PRIVACY_CAVEAT)
    return rules.build()


def _step_free(ctx: PlanContext, profile: Profile) -> SubScore | None:
    if not (profile.step_free_required or profile.aging_in_place):
        return None

    rules = Rules("step_free_access")
    rules.note(STEP_FREE_CAVEAT)

    stairs = list(ctx.pass_b.stairs)
    rules.penalty(25, bool(stairs), f"{len(stairs)} internal stair run(s) on this level.")
    rules.bonus(15, not stairs, "All habitable spaces shown are on one level.")

    stepped = [
        lc for lc in ctx.pass_b.level_changes
        if any(w in lc.location.lower()
               for w in ("entry", "entrance", "porch", "door", "stoop"))
    ]
    rules.penalty(
        10, bool(stepped),
        f"{len(stepped)} entry point(s) have a level change.",
        count=len(stepped) or 1,
    )
    return rules.build()


SUBSCORE_BUILDERS = (_child_safety, _work_from_home, _kitchen, _guest_capacity, _step_free)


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
        label = category.category.replace("_", " ")
        text = (
            f"{label}: {worst.note}"
            if worst and worst.note
            else f"{label} scores {category.score} with nothing flagged"
        )
        ranked.append((priority, category.category, text))

    for sub in sub_scores:
        gap = 100.0 - sub.score
        weight = weights.get(SUBSCORE_CATEGORY.get(sub.name, "layout_flow"), 1.0)
        priority = weight * gap * SUBSCORE_SEVERITY
        # Priorities describe what is wrong. A sub-score's first *finding* may
        # well be good news, so only a concern is eligible here.
        label = sub.name.replace("_", " ")
        text = (
            f"{label}: {sub.concerns[0]}"
            if sub.concerns
            else f"{label} scores {sub.score} with nothing flagged"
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
            direction = "above" if divergence > 0 else "below"
            heaviest = max(scored, key=lambda c: weights.get(c.category, 1.0))
            conflict = (
                f"Weighted fit scored {round(fit, 1)}, which is {abs(round(divergence, 1))} "
                f"points {direction} the general score of {general_score}. That exceeds the "
                f"{config.MAX_FIT_DIVERGENCE:.0f}-point tolerance and indicates a rule "
                f"conflict rather than an insight — the heaviest weight sits on "
                f"{heaviest.category.replace('_', ' ')}. The fit score has been clamped."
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
