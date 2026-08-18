"""The scoring signals from spec section 3, one function per row of the tables.

Signals are enumerable on purpose: the coverage gate needs a denominator, so
"how many signals does this category have" has to be a fact about the code, not
something a human keeps in sync with a comment.

Each signal returns an Outcome. `resolved=False` means the inputs to answer it
were never extracted — that is different from answering "no", and only the
former counts against coverage.

Three signals are specific to how an Iranian plan is read and are marked as
such below: the واحد جنوبی question under natural light, the مسیر مهمان question
under privacy, and آشپزخانه→پذیرایی under layout flow. Notes are written in
Persian because they are what the reader sees, verbatim, in the report.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

from .. import fa
from ..derive import PlanContext
from ..schemas import DOORED_KINDS, SpaceDerived

# پذیرایی is a social room like a نشیمن: a bedroom door opening onto it is the
# same privacy problem, and more so when guests are in it.
SOCIAL_LIVING_TYPES = frozenset({"living", "dining", "reception"})
COVERED_OUTDOOR_TYPES = frozenset({"porch", "terrace", "balcony"})
# بالکن آپارتمانی at ۶ مترمربع is already usable, unlike the 12 sqm porch the
# spec's imperial threshold assumed.
COVERED_OUTDOOR_MIN_SQM = 6.0
WC_TYPES = frozenset({"bathroom", "toilet"})


@dataclass(slots=True)
class Outcome:
    value: Any = None
    delta: float = 0.0
    note: str | None = None
    resolved: bool = True
    cap: float | None = None


def unresolved(reason: str) -> Outcome:
    return Outcome(value=None, delta=0.0, note=reason, resolved=False)


@dataclass(slots=True)
class Signal:
    name: str
    fn: Callable[[PlanContext], Outcome]


# --- shared helpers ----------------------------------------------------------


def _envelope_ids(ctx: PlanContext) -> set[str]:
    return {e.id for e in ctx.pass_c.spaces}


def _has_envelope(ctx: PlanContext, space: SpaceDerived) -> bool:
    return space.id in _envelope_ids(ctx)


def _topology_known(ctx: PlanContext) -> bool:
    return bool(ctx.pass_b.openings)


def _anchor(ctx: PlanContext) -> str | None:
    """A sensible 'front door' vantage point for reachability questions."""
    front = ctx.entry_space_id("front")
    if front:
        return front
    for space in ctx.derived.spaces:
        if space.zone == "circulation":
            return space.id
    for space in ctx.derived.spaces:
        if space.zone == "social":
            return space.id
    return None


def _doored_neighbours_of_type(ctx: PlanContext, space_id: str, types: frozenset[str]) -> int:
    count = 0
    for neighbour, kinds in ctx.graph.neighbours(space_id).items():
        target = ctx.by_id.get(neighbour)
        if target and target.type in types and (kinds & DOORED_KINDS):
            count += 1
    return count


def _guest_rooms(ctx: PlanContext) -> list[SpaceDerived]:
    """Where a guest is received: پذیرایی if the plan draws one, else نشیمن."""
    return ctx.spaces_of_type("reception") or ctx.spaces_of_type("living")


OPEN_KINDS = frozenset({"open_boundary", "cased_opening"})


@dataclass(slots=True)
class ServingPath:
    """The kitchen→پذیرایی route, described the way serving guests feels."""

    hops: int
    crosses_private: bool
    fully_open: bool


def serving_path(ctx: PlanContext) -> ServingPath | None:
    """Shortest route from a kitchen to the guest room, or None if there is none.

    `fully_open` matters as much as the hop count: آشپزخانه → ناهارخوری → هال →
    پذیرایی is three hops but reads as one continuous space when no door closes
    along it, and carrying a tray through it is nothing like carrying one down a
    corridor.
    """
    kitchens = ctx.spaces_of_type("kitchen")
    rooms = _guest_rooms(ctx)
    best: ServingPath | None = None
    for kitchen in kitchens:
        for room in rooms:
            path = ctx.graph.shortest_path(kitchen.id, room.id)
            if path is None:
                continue
            hops = len(path) - 1
            crosses_private = any(
                ctx.by_id.get(n) and ctx.by_id[n].zone == "private" for n in path[1:-1]
            )
            fully_open = all(
                ctx.graph.kinds_between(a, b) & OPEN_KINDS
                for a, b in zip(path, path[1:], strict=False)
            )
            candidate = ServingPath(hops, crosses_private, fully_open)
            if best is None or hops < best.hops:
                best = candidate
    return best


# --- Natural light -----------------------------------------------------------


def _daylit_ratio(ctx: PlanContext) -> Outcome:
    ratio = ctx.derived.daylit_ratio
    if ratio is None:
        return unresolved(
            ctx.derived.null_reasons.get("daylit_ratio", "نسبت نورگیری در دسترس نیست")
        )
    if ratio >= 0.9:
        return Outcome(ratio, 12.0, "تقریباً همه‌ی فضاهای اصلی بازشوی بیرونی دارند")
    if ratio >= 0.7:
        return Outcome(ratio, 5.0, "بیشتر فضاهای اصلی بازشوی بیرونی دارند")
    if ratio < 0.5:
        return Outcome(ratio, -15.0, "کمتر از نیمی از فضاهای اصلی بازشوی بیرونی دارند")
    return Outcome(ratio, 0.0, "نور طبیعی به سهم متوسطی از فضاهای اصلی می‌رسد")


def _dual_aspect_ratio(ctx: PlanContext) -> Outcome:
    ratio = ctx.derived.dual_aspect_ratio
    if ratio is None:
        return unresolved(
            ctx.derived.null_reasons.get(
                "dual_aspect_ratio", "نسبت فضاهای دو‌نبش در دسترس نیست"
            )
        )
    if ratio >= 0.4:
        return Outcome(ratio, 8.0, "سهم خوبی از فضاها روی دو جبهه یا بیشتر بازشو دارند")
    return Outcome(ratio, 0.0, "فضاهای کمی روی بیش از یک جبهه بازشو دارند")


def _south_facing(ctx: PlanContext) -> Outcome:
    """واحد جنوبی: سهم فضاهای اصلی با بازشوی رو به جنوب.

    در اقلیم ایران آفتاب زمستانی از جنوب می‌آید و «شمالی یا جنوبی بودن واحد»
    اولین چیزی است که خریدار می‌پرسد. وقتی فلش شمال روی نقشه نباشد این نتیجه
    روی فرضِ «بالای برگه = شمال» بنا شده و گزارش همان‌جا این را می‌گوید.
    """
    ratio = ctx.derived.south_facing_ratio
    if ratio is None:
        return unresolved(
            ctx.derived.null_reasons.get(
                "south_facing_ratio", "داده‌ی جهت بازشوها استخراج نشد"
            )
        )
    if ratio >= 0.5:
        return Outcome(ratio, 8.0, "بیش از نیمی از فضاهای اصلی بازشوی رو به جنوب دارند")
    if ratio == 0.0:
        return Outcome(ratio, -8.0, "هیچ فضای اصلی بازشوی رو به جنوب ندارد")
    return Outcome(ratio, 0.0, "سهم کمی از فضاهای اصلی بازشوی رو به جنوب دارند")


def _windowless_bathrooms(ctx: PlanContext) -> Outcome:
    """حمام و سرویس بهداشتی هر دو: بازشو نداشتن‌شان یک مسئله است."""
    wcs = ctx.spaces_of_type(*WC_TYPES)
    if not wcs:
        return Outcome(0, 0.0, "در این طبقه حمام یا سرویس بهداشتی شناسایی نشد")
    known = [b for b in wcs if _has_envelope(ctx, b)]
    if not known:
        return unresolved("برای هیچ حمام یا سرویسی داده‌ی پوسته‌ی بیرونی استخراج نشد")
    count = sum(1 for b in known if b.exterior_opening_count == 0)
    return Outcome(
        count, max(-8.0, -4.0 * count), f"{fa.num(count)} حمام/سرویس بدون بازشوی بیرونی"
    )


def _windowless_kitchen(ctx: PlanContext) -> Outcome:
    kitchens = ctx.spaces_of_type("kitchen")
    if not kitchens:
        return Outcome(False, 0.0, "در این طبقه آشپزخانه‌ای شناسایی نشد")
    known = [k for k in kitchens if _has_envelope(ctx, k)]
    if not known:
        return unresolved("برای آشپزخانه داده‌ی پوسته‌ی بیرونی استخراج نشد")
    windowless = any(k.exterior_opening_count == 0 for k in known)
    return Outcome(
        windowless,
        -10.0 if windowless else 0.0,
        "آشپزخانه بازشوی بیرونی ندارد" if windowless else "آشپزخانه بازشوی بیرونی دارد",
    )


def _open_social_zone_two_walls(ctx: PlanContext) -> Outcome:
    group = set(ctx.derived.open_social_group_ids)
    if not group:
        if not _topology_known(ctx):
            return unresolved("بازشویی استخراج نشد، پس فضای یکپارچه قابل تشخیص نیست")
        return Outcome(False, 0.0, "هیچ دو فضای جمعی بدون دیوار به هم نمی‌رسند")
    walls: set[str] = set()
    for space_id in group:
        space = ctx.by_id.get(space_id)
        if space:
            walls.update(space.exterior_opening_walls)
    qualifies = len(walls) >= 2
    return Outcome(
        sorted(walls),
        6.0 if qualifies else 0.0,
        "فضای جمعی یکپارچه از دو جبهه یا بیشتر نور می‌گیرد"
        if qualifies
        else "فضای جمعی یکپارچه فقط از یک جبهه نور می‌گیرد",
    )


def _bedrooms_without_opening(ctx: PlanContext) -> Outcome:
    bedrooms = ctx.spaces_of_type("bedroom")
    if not bedrooms:
        return Outcome(0, 0.0, "در این طبقه اتاق خوابی شناسایی نشد")
    known = [b for b in bedrooms if _has_envelope(ctx, b)]
    if not known:
        return unresolved("برای هیچ اتاق خوابی داده‌ی پوسته‌ی بیرونی استخراج نشد")
    count = sum(1 for b in known if b.exterior_opening_count == 0)
    return Outcome(count, -8.0 * count, f"{fa.num(count)} اتاق خواب بدون بازشوی بیرونی")


NATURAL_LIGHT = [
    Signal("daylit_ratio", _daylit_ratio),
    Signal("dual_aspect_ratio", _dual_aspect_ratio),
    Signal("south_facing_ratio", _south_facing),
    Signal("windowless_bathrooms", _windowless_bathrooms),
    Signal("windowless_kitchen", _windowless_kitchen),
    Signal("open_social_zone_two_walls", _open_social_zone_two_walls),
    Signal("bedrooms_without_exterior_opening", _bedrooms_without_opening),
]


# --- Space efficiency --------------------------------------------------------


def _circulation_ratio(ctx: PlanContext) -> Outcome:
    ratio = ctx.derived.circulation_ratio
    if ratio is None:
        return unresolved("هیچ فضایی شناسایی نشد")
    if ratio <= 0.15:
        return Outcome(ratio, 8.0, "سهم بسیار کمی از پلان صرف راهرو و دسترسی شده است")
    if ratio >= 0.30:
        return Outcome(ratio, -10.0, "سهم بزرگی از فضاها راهرو و دسترسی است")
    return Outcome(ratio, 0.0, "راهرو و دسترسی سهم متعادلی از پلان دارد")


def _smallest_bedroom(ctx: PlanContext) -> Outcome:
    smallest = ctx.derived.smallest_bedroom_sqm
    if smallest is None:
        return unresolved(
            ctx.derived.null_reasons.get("bedroom_areas", "مساحت اتاق خواب‌ها در دسترس نیست")
        )
    if smallest >= 11.0:
        return Outcome(smallest, 6.0, "کوچک‌ترین اتاق خواب هم اندازه‌ی دست‌ودل‌بازی دارد")
    if smallest < 8.5:
        return Outcome(smallest, -10.0, "کوچک‌ترین اتاق خواب تنگ است")
    return Outcome(smallest, 0.0, "کوچک‌ترین اتاق خواب قابل استفاده است")


def _bedroom_spread(ctx: PlanContext) -> Outcome:
    spread = ctx.derived.bedroom_area_spread
    if spread is None:
        return unresolved(
            ctx.derived.null_reasons.get(
                "bedroom_areas", "مساحت کمتر از دو اتاق خواب در دسترس است"
            )
        )
    if spread > 1.5:
        return Outcome(spread, -6.0, "اندازه‌ی اتاق خواب‌ها به‌شکل محسوسی نابرابر است")
    return Outcome(spread, 0.0, "اندازه‌ی اتاق خواب‌ها به هم نزدیک است")


def _storage_per_bedroom(ctx: PlanContext) -> Outcome:
    value = ctx.derived.storage_per_bedroom
    if value is None:
        return unresolved(
            ctx.derived.null_reasons.get("storage_per_bedroom", "نسبت انباری در دسترس نیست")
        )
    if value >= 1.0:
        return Outcome(value, 8.0, "به ازای هر اتاق خواب دست‌کم یک فضای انباری یا کمد وجود دارد")
    if value < 0.5:
        return Outcome(value, -8.0, "فضای انباری و کمد نسبت به تعداد اتاق خواب کم است")
    return Outcome(value, 0.0, "فضای انباری و کمد در حد متوسط است")


def _dead_end_corridors(ctx: PlanContext) -> Outcome:
    if not _topology_known(ctx):
        return unresolved("بازشویی استخراج نشد، پس راهروها قابل ردیابی نیستند")
    ids = ctx.derived.dead_end_corridor_ids
    return Outcome(len(ids), -5.0 * len(ids), f"{fa.num(len(ids))} راهروی بن‌بست که فقط یک اتاق را سرویس می‌دهد")


def _dimension_coverage_cap(ctx: PlanContext) -> Outcome:
    from .. import config

    coverage = ctx.derived.dimension_coverage
    if coverage is None:
        return unresolved("هیچ فضایی شناسایی نشد")
    if coverage < config.LOW_DIMENSION_COVERAGE_THRESHOLD:
        return Outcome(
            coverage,
            0.0,
            "کمتر از نیمی از فضاها ابعاد چاپ‌شده دارند، پس این امتیاز سقف خورده است",
            cap=config.LOW_DIMENSION_COVERAGE_CAP,
        )
    return Outcome(coverage, 0.0, "بیشتر فضاها ابعاد چاپ‌شده دارند")


SPACE_EFFICIENCY = [
    Signal("circulation_ratio", _circulation_ratio),
    Signal("smallest_bedroom_area", _smallest_bedroom),
    Signal("bedroom_area_spread", _bedroom_spread),
    Signal("storage_per_bedroom", _storage_per_bedroom),
    Signal("dead_end_corridors", _dead_end_corridors),
    Signal("dimension_coverage", _dimension_coverage_cap),
]


# --- Privacy -----------------------------------------------------------------


def _split_plan(ctx: PlanContext) -> Outcome:
    master = ctx.derived.master_id
    others = [b for b in ctx.derived.bedroom_ids if b != master]
    if master is None:
        return unresolved(
            ctx.derived.null_reasons.get("master_id", "اتاق خواب اصلی مشخص نیست")
        )
    if not others:
        return Outcome(False, 0.0, "این طبقه فقط یک اتاق خواب دارد")
    verdicts = [
        ctx.graph.passes_through_social(master, other, ctx.zone_of) for other in others
    ]
    if any(v is None for v in verdicts):
        return unresolved("بعضی اتاق خواب‌ها در توپولوژی استخراج‌شده به هم متصل نیستند")
    split = all(verdicts)
    return Outcome(
        split,
        15.0 if split else 0.0,
        "هر مسیری از اتاق خواب اصلی به بقیه از یک فضای جمعی می‌گذرد"
        if split
        else "اتاق خواب اصلی راهروی مشترکی با بقیه‌ی اتاق‌ها دارد",
    )


def _master_bedroom_distance(ctx: PlanContext) -> Outcome:
    master = ctx.derived.master_id
    others = [b for b in ctx.derived.bedroom_ids if b != master]
    if master is None:
        return unresolved(
            ctx.derived.null_reasons.get("master_id", "اتاق خواب اصلی مشخص نیست")
        )
    if not others:
        return Outcome(None, 0.0, "این طبقه فقط یک اتاق خواب دارد")
    distances = [d for d in (ctx.graph.distance(master, o) for o in others) if d is not None]
    if not distances:
        return unresolved("در توپولوژی استخراج‌شده مسیری میان اتاق خواب‌ها وجود ندارد")
    nearest = min(distances)
    if nearest >= 3:
        return Outcome(nearest, 8.0, "اتاق خواب اصلی از بقیه‌ی اتاق‌ها خوب جدا شده است")
    if nearest == 1:
        return Outcome(nearest, -10.0, "اتاق خواب اصلی درست کنار یک اتاق خواب دیگر باز می‌شود")
    return Outcome(nearest, 0.0, "اتاق خواب اصلی فاصله‌ی کوتاهی با بقیه دارد")


def _bathroom_onto_social(ctx: PlanContext) -> Outcome:
    if not _topology_known(ctx):
        return unresolved("بازشویی استخراج نشد")
    count = sum(
        _doored_neighbours_of_type(ctx, b.id, SOCIAL_LIVING_TYPES)
        for b in ctx.spaces_of_type(*WC_TYPES)
    )
    return Outcome(
        count, -8.0 * count, f"{fa.num(count)} در حمام/سرویس مستقیماً به نشیمن یا پذیرایی باز می‌شود"
    )


def _bedroom_onto_social(ctx: PlanContext) -> Outcome:
    if not _topology_known(ctx):
        return unresolved("بازشویی استخراج نشد")
    count = sum(
        _doored_neighbours_of_type(ctx, b.id, SOCIAL_LIVING_TYPES)
        for b in ctx.spaces_of_type("bedroom")
    )
    return Outcome(
        count, -6.0 * count, f"{fa.num(count)} در اتاق خواب مستقیماً به نشیمن یا پذیرایی باز می‌شود"
    )


def _entry_sightline(ctx: PlanContext) -> Outcome:
    """Proxy for sightline: the entry connects to a private space with nothing
    that closes — an open boundary or a cased opening, not a door."""
    entry = ctx.entry_space_id("front")
    if entry is None:
        return unresolved("ورودی اصلی شناسایی نشد")
    open_kinds = {"open_boundary", "cased_opening"}
    exposed = [
        neighbour
        for neighbour, kinds in ctx.graph.neighbours(entry).items()
        if (kinds & open_kinds) and (ctx.by_id.get(neighbour) and ctx.by_id[neighbour].zone == "private")
    ]
    return Outcome(
        exposed,
        -8.0 if exposed else 0.0,
        "از ورودی مستقیماً داخل یک فضای خصوصی دیده می‌شود"
        if exposed
        else "ورودی مستقیماً به فضای خصوصی باز نمی‌شود",
    )


def _guest_route_privacy(ctx: PlanContext) -> Outcome:
    """مسیر مهمان: از در ورودی تا پذیرایی، بدون عبور از فضای خصوصی.

    این همان چیزی است که در خانه‌ی ایرانی «حریم» نامیده می‌شود: مهمان باید
    بتواند به پذیرایی برسد بدون آنکه از جلوی اتاق خواب یا حمام رد شود. پلانی که
    این را رعایت نکند، هر بار که مهمان می‌آید کل خانه را درگیر می‌کند.
    """
    entry = ctx.entry_space_id("front")
    if entry is None:
        return unresolved("ورودی اصلی شناسایی نشد")
    rooms = _guest_rooms(ctx)
    if not rooms:
        return unresolved("پذیرایی یا نشیمنی شناسایی نشد که مسیر مهمان به آن سنجیده شود")
    if not _topology_known(ctx):
        return unresolved("بازشویی استخراج نشد، پس مسیر مهمان قابل ردیابی نیست")

    crossed: list[str] = []
    reachable = False
    for room in rooms:
        if room.id == entry:
            return Outcome([], 10.0, "ورودی مستقیماً به فضای پذیرایی باز می‌شود")
        path = ctx.graph.shortest_path(entry, room.id)
        if path is None:
            continue
        reachable = True
        private = [n for n in path[1:-1] if ctx.by_id.get(n) and ctx.by_id[n].zone == "private"]
        if not private:
            return Outcome([], 10.0, "مهمان بدون عبور از فضای خصوصی به پذیرایی می‌رسد")
        crossed = private
    if not reachable:
        return unresolved("در توپولوژی استخراج‌شده مسیری از ورودی به پذیرایی نیست")
    return Outcome(
        crossed, -12.0, "مسیر ورودی تا پذیرایی از فضای خصوصی عبور می‌کند"
    )


def _master_ensuite(ctx: PlanContext) -> Outcome:
    master = ctx.derived.master_id
    if master is None:
        return unresolved(
            ctx.derived.null_reasons.get("master_id", "اتاق خواب اصلی مشخص نیست")
        )
    for bathroom in ctx.spaces_of_type(*WC_TYPES):
        neighbours = set(ctx.graph.neighbours(bathroom.id))
        if neighbours == {master}:
            return Outcome(bathroom.id, 6.0, "اتاق خواب اصلی سرویس اختصاصی دارد")
    return Outcome(None, 0.0, "هیچ سرویسی فقط به اتاق خواب اصلی باز نمی‌شود")


PRIVACY = [
    Signal("split_plan", _split_plan),
    Signal("master_to_nearest_bedroom_distance", _master_bedroom_distance),
    Signal("bathroom_door_onto_social", _bathroom_onto_social),
    Signal("bedroom_door_onto_social", _bedroom_onto_social),
    Signal("entry_sightline_to_private", _entry_sightline),
    Signal("guest_route_privacy", _guest_route_privacy),
    Signal("master_ensuite", _master_ensuite),
]


# --- Layout flow -------------------------------------------------------------


def _kitchen_dining(ctx: PlanContext) -> Outcome:
    kitchens = ctx.spaces_of_type("kitchen")
    dinings = ctx.spaces_of_type("dining")
    if not kitchens or not dinings:
        return unresolved("این طبقه آشپزخانه و ناهارخوریِ هم‌زمان ندارد که نسبت‌شان سنجیده شود")
    best_kind: set[str] = set()
    best_distance: int | None = None
    for kitchen in kitchens:
        for dining in dinings:
            best_kind |= ctx.graph.kinds_between(kitchen.id, dining.id)
            distance = ctx.graph.distance(kitchen.id, dining.id)
            if distance is not None and (best_distance is None or distance < best_distance):
                best_distance = distance
    if best_kind & {"open_boundary", "cased_opening"}:
        return Outcome("open", 10.0, "آشپزخانه مستقیماً به ناهارخوری باز می‌شود")
    if best_distance is None:
        return unresolved("در توپولوژی استخراج‌شده مسیری میان آشپزخانه و ناهارخوری نیست")
    if best_distance >= 3:
        return Outcome(best_distance, -10.0, "آشپزخانه از ناهارخوری خیلی دور است")
    return Outcome(best_distance, 0.0, "آشپزخانه و ناهارخوری نزدیک‌اند اما جدا")


def _kitchen_serves_reception(ctx: PlanContext) -> Outcome:
    """آشپزخانه → پذیرایی: پذیرایی کردن از مهمان نباید از فضای خصوصی رد شود.

    در مهمان‌داری ایرانی چای و میوه مدام میان آشپزخانه و پذیرایی جابه‌جا می‌شود.
    مسیری که از جلوی اتاق خواب‌ها می‌گذرد یا سه گام طول می‌کشد، همان چیزی است
    که ساکن هر شب مهمانی با آن سر می‌کند.
    """
    if not ctx.spaces_of_type("kitchen") or not _guest_rooms(ctx):
        return unresolved("آشپزخانه یا پذیرایی‌ای شناسایی نشد")
    if not _topology_known(ctx):
        return unresolved("بازشویی استخراج نشد، پس مسیر سرویس‌دهی قابل ردیابی نیست")

    route = serving_path(ctx)
    if route is None:
        return unresolved("در توپولوژی استخراج‌شده مسیری از آشپزخانه به پذیرایی نیست")

    if route.crosses_private:
        return Outcome(
            route.hops, -8.0, "سرویس‌دهی از آشپزخانه به پذیرایی از فضای خصوصی عبور می‌کند"
        )
    if route.hops <= 2:
        return Outcome(route.hops, 8.0, "آشپزخانه در دسترس مستقیم پذیرایی است")
    if route.fully_open:
        return Outcome(
            route.hops, 5.0, "آشپزخانه و پذیرایی در یک فضای پیوسته و بدون در به هم می‌رسند"
        )
    return Outcome(route.hops, -6.0, "آشپزخانه برای پذیرایی کردن از مهمان دور است")


def _entry_buffered(ctx: PlanContext) -> Outcome:
    entry = ctx.entry_space_id("front")
    if entry is None:
        return unresolved("ورودی اصلی شناسایی نشد")
    space = ctx.by_id.get(entry)
    buffered = bool(space and space.zone == "circulation")
    return Outcome(
        buffered,
        8.0 if buffered else 0.0,
        "در ورودی پیش از فضاهای جمعی به یک ورودی یا راهرو باز می‌شود"
        if buffered
        else "در ورودی هیچ فضای واسطی مثل هشتی یا راهرو ندارد",
    )


def _entry_into_living(ctx: PlanContext) -> Outcome:
    entry = ctx.entry_space_id("front")
    if entry is None:
        return unresolved("ورودی اصلی شناسایی نشد")
    space = ctx.by_id.get(entry)
    direct = bool(space and space.type in {"living", "reception"})
    return Outcome(
        direct,
        -10.0 if direct else 0.0,
        "در ورودی مستقیماً به نشیمن یا پذیرایی باز می‌شود"
        if direct
        else "در ورودی مستقیماً به نشیمن یا پذیرایی باز نمی‌شود",
    )


def _service_entry_to_kitchen(ctx: PlanContext) -> Outcome:
    kitchens = ctx.spaces_of_type("kitchen")
    if not kitchens:
        return unresolved("این طبقه آشپزخانه ندارد")
    entry = ctx.entry_space_id("garage") or ctx.entry_space_id("service")
    if entry is None:
        return unresolved("ورودی پارکینگ یا ورودی خدماتی شناسایی نشد")
    distances = [
        d for d in (ctx.graph.distance(entry, k.id) for k in kitchens) if d is not None
    ]
    if not distances:
        return unresolved("مسیری از ورودی خدماتی به آشپزخانه وجود ندارد")
    nearest = min(distances)
    if nearest <= 2:
        return Outcome(nearest, 8.0, "خرید با چند قدم از ورودی به آشپزخانه می‌رسد")
    return Outcome(nearest, 0.0, "ورودی خدماتی از آشپزخانه دور است")


def _shared_bathroom_reachable(ctx: PlanContext) -> Outcome:
    wcs = ctx.spaces_of_type(*WC_TYPES)
    if not wcs:
        return unresolved("این طبقه حمام یا سرویس بهداشتی ندارد")
    anchor = _anchor(ctx)
    if anchor is None:
        return unresolved("ورودی یا فضای دسترسی‌ای برای سنجش مسیر وجود ندارد")
    bedroom_ids = set(ctx.derived.bedroom_ids)
    reachable = any(
        ctx.graph.shortest_path(anchor, b.id, exclude=bedroom_ids) is not None
        for b in wcs
        if b.id != anchor
    )
    return Outcome(
        reachable,
        6.0 if reachable else -12.0,
        "سرویس بهداشتی بدون عبور از اتاق خواب در دسترس است"
        if reachable
        else "رسیدن به هر سرویسی مستلزم عبور از یک اتاق خواب است",
    )


def _bedroom_pass_through(ctx: PlanContext) -> Outcome:
    anchor = _anchor(ctx)
    if anchor is None:
        return unresolved("ورودی یا فضای دسترسی‌ای برای سنجش مسیر وجود ندارد")
    if not ctx.derived.bedroom_ids:
        return Outcome(0, 0.0, "این طبقه اتاق خواب ندارد")
    count = sum(
        1
        for bedroom in ctx.derived.bedroom_ids
        if bedroom != anchor and ctx.graph.pass_through_rooms(anchor, bedroom, ctx.zone_of)
    )
    return Outcome(count, -6.0 * count, f"به {fa.num(count)} اتاق خواب فقط از داخل اتاقی دیگر می‌شود رسید")


def _laundry_placement(ctx: PlanContext) -> Outcome:
    laundries = ctx.spaces_of_type("laundry")
    if not laundries:
        return unresolved("این طبقه رختشویخانه ندارد")
    service_entry = ctx.entry_space_id("service") or ctx.entry_space_id("garage")
    bedroom_ids = set(ctx.derived.bedroom_ids)
    for laundry in laundries:
        neighbours = set(ctx.graph.neighbours(laundry.id))
        if neighbours & bedroom_ids or (service_entry and service_entry in neighbours):
            return Outcome(
                laundry.id, 4.0, "رختشویخانه کنار اتاق خواب‌ها یا ورودی خدماتی است"
            )
        for neighbour in neighbours:
            near = ctx.by_id.get(neighbour)
            if near and near.zone == "circulation" and set(ctx.graph.neighbours(neighbour)) & bedroom_ids:
                return Outcome(
                    laundry.id, 4.0, "رختشویخانه به راهروی اتاق خواب‌ها باز می‌شود"
                )
    return Outcome(None, 0.0, "رختشویخانه نه کنار اتاق خواب‌هاست نه کنار ورودی خدماتی")


LAYOUT_FLOW = [
    Signal("kitchen_to_dining", _kitchen_dining),
    Signal("kitchen_serves_reception", _kitchen_serves_reception),
    Signal("entry_buffered", _entry_buffered),
    Signal("entry_opens_into_living", _entry_into_living),
    Signal("service_entry_to_kitchen", _service_entry_to_kitchen),
    Signal("shared_bathroom_reachable", _shared_bathroom_reachable),
    Signal("bedroom_pass_through_rooms", _bedroom_pass_through),
    Signal("laundry_placement", _laundry_placement),
]


# --- Adaptability ------------------------------------------------------------


def _convertible_rooms(ctx: PlanContext) -> Outcome:
    # A zero count is only meaningful if we could have detected one: it needs
    # both topology and printed areas.
    if not _topology_known(ctx) and not ctx.derived.convertible_room_ids:
        return unresolved("بازشویی استخراج نشد، پس فضای قابل تغییر کاربری قابل تشخیص نیست")
    if ctx.derived.dimension_coverage in (None, 0.0) and not ctx.derived.convertible_room_ids:
        return unresolved("مساحت چاپ‌شده‌ای نیست تا اندازه‌ی فضاها با آستانه سنجیده شود")
    count = len(ctx.derived.convertible_room_ids)
    if count >= 2:
        return Outcome(count, 12.0, f"{fa.num(count)} فضا می‌توانند کاربری دیگری بگیرند")
    if count == 1:
        return Outcome(count, 5.0, "یک فضا می‌تواند کاربری دیگری بگیرد")
    return Outcome(count, -12.0, "هیچ فضایی به‌سادگی کاربری دیگری نمی‌گیرد")


def _bath_bed_ratio(ctx: PlanContext) -> Outcome:
    """سرانه‌ی سرویس. سرویس بهداشتی مجزا نیم‌واحد حساب می‌شود.

    یک توالت مستقل مهمان را راه می‌اندازد ولی جای حمام را نمی‌گیرد، پس نه
    می‌شود نادیده‌اش گرفت نه هم‌ارز حمام شمردش.
    """
    beds = len(ctx.derived.bedroom_ids)
    if beds == 0:
        return unresolved("این طبقه اتاق خواب ندارد")
    provision = len(ctx.derived.bathroom_ids) + 0.5 * len(ctx.derived.toilet_ids)
    ratio = round(provision / beds, 3)
    if ratio >= 0.75:
        return Outcome(ratio, 6.0, "تعداد سرویس‌ها نسبت به تعداد اتاق خواب‌ها خوب است")
    if ratio <= 0.34:
        return Outcome(ratio, -8.0, "تعداد سرویس‌ها نسبت به تعداد اتاق خواب‌ها کم است")
    return Outcome(ratio, 0.0, "تعداد سرویس‌ها نسبت به تعداد اتاق خواب‌ها کافی است")


def _open_social_zone(ctx: PlanContext) -> Outcome:
    if not _topology_known(ctx):
        return unresolved("بازشویی استخراج نشد")
    present = bool(ctx.derived.open_social_group_ids)
    return Outcome(
        ctx.derived.open_social_group_ids,
        6.0 if present else 0.0,
        "دو فضای جمعی یا بیشتر به‌صورت یکپارچه به هم می‌رسند"
        if present
        else "فضاهای جمعی با دیوار از هم جدا شده‌اند",
    )


def _reception_and_living(ctx: PlanContext) -> Outcome:
    """پذیرایی و نشیمنِ جدا: پلان می‌تواند یکی را به کاربری دیگری بدهد.

    خانه‌ای که هر دو را دارد می‌تواند نشیمن را اتاق کار یا اتاق کودک کند و
    پذیرایی را برای مهمان نگه دارد؛ خانه‌ای با یک فضای جمعی این انتخاب را ندارد.
    """
    receptions = ctx.derived.reception_ids
    livings = [s.id for s in ctx.spaces_of_type("living")]
    if not receptions and not livings:
        return unresolved("هیچ فضای جمعی شناسایی نشد")
    both = bool(receptions and livings)
    return Outcome(
        both,
        6.0 if both else 0.0,
        "پذیرایی و نشیمن جدا از هم‌اند و یکی می‌تواند کاربری دیگری بگیرد"
        if both
        else "پلان فقط یک فضای جمعی دارد",
    )


def _covered_outdoor(ctx: PlanContext) -> Outcome:
    outdoor = [s for s in ctx.derived.spaces if s.type in COVERED_OUTDOOR_TYPES]
    if not outdoor:
        return Outcome(False, 0.0, "این طبقه بالکن یا تراسی ندارد")
    sized = [s for s in outdoor if s.dimension.area_sqm is not None]
    if not sized:
        return unresolved("بالکن یا تراس ترسیم شده اما ابعاد چاپ‌شده ندارد")
    largest = max(s.dimension.area_sqm or 0.0 for s in sized)
    qualifies = largest >= COVERED_OUTDOOR_MIN_SQM
    return Outcome(
        largest,
        6.0 if qualifies else 0.0,
        "بالکن یا تراس به اندازه‌ی قابل استفاده هست" if qualifies else "بالکن یا تراس کوچک است",
    )


def _bedroom_count(ctx: PlanContext) -> Outcome:
    count = len(ctx.derived.bedroom_ids)
    if count >= 3:
        return Outcome(count, 5.0, f"{fa.num(count)} اتاق خواب به پلان فضای تغییر کاربری می‌دهد")
    return Outcome(count, 0.0, f"{fa.num(count)} اتاق خواب دامنه‌ی تغییر کاربری پلان را محدود می‌کند")


ADAPTABILITY = [
    Signal("convertible_rooms", _convertible_rooms),
    Signal("bathrooms_per_bedroom", _bath_bed_ratio),
    Signal("open_social_zone", _open_social_zone),
    Signal("reception_and_living_separate", _reception_and_living),
    Signal("covered_outdoor_space", _covered_outdoor),
    Signal("bedroom_count", _bedroom_count),
]


CATEGORIES: dict[str, list[Signal]] = {
    "natural_light": NATURAL_LIGHT,
    "space_efficiency": SPACE_EFFICIENCY,
    "privacy": PRIVACY,
    "layout_flow": LAYOUT_FLOW,
    "adaptability": ADAPTABILITY,
}
