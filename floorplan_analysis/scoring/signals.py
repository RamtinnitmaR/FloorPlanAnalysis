"""The scoring signals from spec section 3, one function per row of the tables.

Signals are enumerable on purpose: the coverage gate needs a denominator, so
"how many signals does this category have" has to be a fact about the code, not
something a human keeps in sync with a comment.

Each signal returns an Outcome. `resolved=False` means the inputs to answer it
were never extracted — that is different from answering "no", and only the
former counts against coverage.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

from ..derive import PlanContext
from ..schemas import DOORED_KINDS, SpaceDerived

SOCIAL_LIVING_TYPES = frozenset({"living", "dining"})
COVERED_OUTDOOR_TYPES = frozenset({"porch", "terrace"})
COVERED_OUTDOOR_MIN_SQM = 12.0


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


# --- Natural light -----------------------------------------------------------


def _daylit_ratio(ctx: PlanContext) -> Outcome:
    ratio = ctx.derived.daylit_ratio
    if ratio is None:
        return unresolved(
            ctx.derived.null_reasons.get("daylit_ratio", "daylit ratio unavailable")
        )
    if ratio >= 0.9:
        return Outcome(ratio, 12.0, "nearly every habitable room has an exterior opening")
    if ratio >= 0.7:
        return Outcome(ratio, 5.0, "most habitable rooms have an exterior opening")
    if ratio < 0.5:
        return Outcome(ratio, -15.0, "fewer than half the habitable rooms have an exterior opening")
    return Outcome(ratio, 0.0, "daylight reaches a middling share of habitable rooms")


def _dual_aspect_ratio(ctx: PlanContext) -> Outcome:
    ratio = ctx.derived.dual_aspect_ratio
    if ratio is None:
        return unresolved(
            ctx.derived.null_reasons.get("dual_aspect_ratio", "dual aspect ratio unavailable")
        )
    if ratio >= 0.4:
        return Outcome(ratio, 8.0, "a good share of rooms have openings on two or more walls")
    return Outcome(ratio, 0.0, "few rooms have openings on more than one wall")


def _windowless_bathrooms(ctx: PlanContext) -> Outcome:
    bathrooms = ctx.spaces_of_type("bathroom")
    if not bathrooms:
        return Outcome(0, 0.0, "no bathrooms identified on this level")
    known = [b for b in bathrooms if _has_envelope(ctx, b)]
    if not known:
        return unresolved("no envelope data was extracted for any bathroom")
    count = sum(1 for b in known if b.exterior_opening_count == 0)
    return Outcome(count, max(-8.0, -4.0 * count), f"{count} bathroom(s) without an exterior opening")


def _windowless_kitchen(ctx: PlanContext) -> Outcome:
    kitchens = ctx.spaces_of_type("kitchen")
    if not kitchens:
        return Outcome(False, 0.0, "no kitchen identified on this level")
    known = [k for k in kitchens if _has_envelope(ctx, k)]
    if not known:
        return unresolved("no envelope data was extracted for the kitchen")
    windowless = any(k.exterior_opening_count == 0 for k in known)
    return Outcome(
        windowless,
        -10.0 if windowless else 0.0,
        "kitchen has no exterior opening" if windowless else "kitchen has an exterior opening",
    )


def _open_social_zone_two_walls(ctx: PlanContext) -> Outcome:
    group = set(ctx.derived.open_social_group_ids)
    if not group:
        if not _topology_known(ctx):
            return unresolved("no openings were extracted, so open zones cannot be identified")
        return Outcome(False, 0.0, "no two social spaces flow together without a wall")
    walls: set[str] = set()
    for space_id in group:
        space = ctx.by_id.get(space_id)
        if space:
            walls.update(space.exterior_opening_walls)
    qualifies = len(walls) >= 2
    return Outcome(
        sorted(walls),
        6.0 if qualifies else 0.0,
        "the open social zone draws light from two or more walls"
        if qualifies
        else "the open social zone draws light from a single wall",
    )


def _bedrooms_without_opening(ctx: PlanContext) -> Outcome:
    bedrooms = ctx.spaces_of_type("bedroom")
    if not bedrooms:
        return Outcome(0, 0.0, "no bedrooms identified on this level")
    known = [b for b in bedrooms if _has_envelope(ctx, b)]
    if not known:
        return unresolved("no envelope data was extracted for any bedroom")
    count = sum(1 for b in known if b.exterior_opening_count == 0)
    return Outcome(count, -8.0 * count, f"{count} bedroom(s) without an exterior opening")


NATURAL_LIGHT = [
    Signal("daylit_ratio", _daylit_ratio),
    Signal("dual_aspect_ratio", _dual_aspect_ratio),
    Signal("windowless_bathrooms", _windowless_bathrooms),
    Signal("windowless_kitchen", _windowless_kitchen),
    Signal("open_social_zone_two_walls", _open_social_zone_two_walls),
    Signal("bedrooms_without_exterior_opening", _bedrooms_without_opening),
]


# --- Space efficiency --------------------------------------------------------


def _circulation_ratio(ctx: PlanContext) -> Outcome:
    ratio = ctx.derived.circulation_ratio
    if ratio is None:
        return unresolved("no spaces were identified")
    if ratio <= 0.15:
        return Outcome(ratio, 8.0, "very little floor area is given over to circulation")
    if ratio >= 0.30:
        return Outcome(ratio, -10.0, "a large share of the spaces are circulation")
    return Outcome(ratio, 0.0, "circulation takes a moderate share of the plan")


def _smallest_bedroom(ctx: PlanContext) -> Outcome:
    smallest = ctx.derived.smallest_bedroom_sqm
    if smallest is None:
        return unresolved(
            ctx.derived.null_reasons.get("bedroom_areas", "no bedroom areas available")
        )
    if smallest >= 11.0:
        return Outcome(smallest, 6.0, "the smallest bedroom is generously sized")
    if smallest < 8.5:
        return Outcome(smallest, -10.0, "the smallest bedroom is tight")
    return Outcome(smallest, 0.0, "the smallest bedroom is workable")


def _bedroom_spread(ctx: PlanContext) -> Outcome:
    spread = ctx.derived.bedroom_area_spread
    if spread is None:
        return unresolved(
            ctx.derived.null_reasons.get(
                "bedroom_areas", "fewer than two bedroom areas available"
            )
        )
    if spread > 1.5:
        return Outcome(spread, -6.0, "bedroom sizes are markedly uneven")
    return Outcome(spread, 0.0, "bedroom sizes are comparable")


def _storage_per_bedroom(ctx: PlanContext) -> Outcome:
    value = ctx.derived.storage_per_bedroom
    if value is None:
        return unresolved(
            ctx.derived.null_reasons.get("storage_per_bedroom", "storage ratio unavailable")
        )
    if value >= 1.0:
        return Outcome(value, 8.0, "at least one dedicated storage space per bedroom")
    if value < 0.5:
        return Outcome(value, -8.0, "dedicated storage is thin relative to bedroom count")
    return Outcome(value, 0.0, "storage provision is moderate")


def _dead_end_corridors(ctx: PlanContext) -> Outcome:
    if not _topology_known(ctx):
        return unresolved("no openings were extracted, so corridors cannot be traced")
    ids = ctx.derived.dead_end_corridor_ids
    return Outcome(len(ids), -5.0 * len(ids), f"{len(ids)} dead-end corridor(s) serving one room")


def _dimension_coverage_cap(ctx: PlanContext) -> Outcome:
    from .. import config

    coverage = ctx.derived.dimension_coverage
    if coverage is None:
        return unresolved("no spaces were identified")
    if coverage < config.LOW_DIMENSION_COVERAGE_THRESHOLD:
        return Outcome(
            coverage,
            0.0,
            "fewer than half the spaces carry a printed dimension, so this score is capped",
            cap=config.LOW_DIMENSION_COVERAGE_CAP,
        )
    return Outcome(coverage, 0.0, "most spaces carry a printed dimension")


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
            ctx.derived.null_reasons.get("master_id", "the primary bedroom is unidentified")
        )
    if not others:
        return Outcome(False, 0.0, "there is only one bedroom on this level")
    verdicts = [
        ctx.graph.passes_through_social(master, other, ctx.zone_of) for other in others
    ]
    if any(v is None for v in verdicts):
        return unresolved("some bedrooms are not connected in the extracted topology")
    split = all(verdicts)
    return Outcome(
        split,
        15.0 if split else 0.0,
        "every route between the primary bedroom and the others crosses a social space"
        if split
        else "the primary bedroom shares circulation with the other bedrooms",
    )


def _master_bedroom_distance(ctx: PlanContext) -> Outcome:
    master = ctx.derived.master_id
    others = [b for b in ctx.derived.bedroom_ids if b != master]
    if master is None:
        return unresolved(
            ctx.derived.null_reasons.get("master_id", "the primary bedroom is unidentified")
        )
    if not others:
        return Outcome(None, 0.0, "there is only one bedroom on this level")
    distances = [d for d in (ctx.graph.distance(master, o) for o in others) if d is not None]
    if not distances:
        return unresolved("no route between bedrooms exists in the extracted topology")
    nearest = min(distances)
    if nearest >= 3:
        return Outcome(nearest, 8.0, "the primary bedroom is well separated from the others")
    if nearest == 1:
        return Outcome(nearest, -10.0, "the primary bedroom opens directly beside another bedroom")
    return Outcome(nearest, 0.0, "the primary bedroom sits a short hop from the others")


def _bathroom_onto_social(ctx: PlanContext) -> Outcome:
    if not _topology_known(ctx):
        return unresolved("no openings were extracted")
    count = sum(
        _doored_neighbours_of_type(ctx, b.id, SOCIAL_LIVING_TYPES)
        for b in ctx.spaces_of_type("bathroom")
    )
    return Outcome(count, -8.0 * count, f"{count} bathroom door(s) open onto a living or dining space")


def _bedroom_onto_social(ctx: PlanContext) -> Outcome:
    if not _topology_known(ctx):
        return unresolved("no openings were extracted")
    count = sum(
        _doored_neighbours_of_type(ctx, b.id, SOCIAL_LIVING_TYPES)
        for b in ctx.spaces_of_type("bedroom")
    )
    return Outcome(count, -6.0 * count, f"{count} bedroom door(s) open onto a living or dining space")


def _entry_sightline(ctx: PlanContext) -> Outcome:
    """Proxy for sightline: the entry connects to a private space with nothing
    that closes — an open boundary or a cased opening, not a door."""
    entry = ctx.entry_space_id("front")
    if entry is None:
        return unresolved("no front entry was identified")
    open_kinds = {"open_boundary", "cased_opening"}
    exposed = [
        neighbour
        for neighbour, kinds in ctx.graph.neighbours(entry).items()
        if (kinds & open_kinds) and (ctx.by_id.get(neighbour) and ctx.by_id[neighbour].zone == "private")
    ]
    return Outcome(
        exposed,
        -8.0 if exposed else 0.0,
        "the front entry looks straight into a private space"
        if exposed
        else "the front entry does not open directly onto a private space",
    )


def _master_ensuite(ctx: PlanContext) -> Outcome:
    master = ctx.derived.master_id
    if master is None:
        return unresolved(
            ctx.derived.null_reasons.get("master_id", "the primary bedroom is unidentified")
        )
    for bathroom in ctx.spaces_of_type("bathroom"):
        neighbours = set(ctx.graph.neighbours(bathroom.id))
        if neighbours == {master}:
            return Outcome(bathroom.id, 6.0, "the primary bedroom has a private ensuite")
    return Outcome(None, 0.0, "no bathroom opens off the primary bedroom alone")


PRIVACY = [
    Signal("split_plan", _split_plan),
    Signal("master_to_nearest_bedroom_distance", _master_bedroom_distance),
    Signal("bathroom_door_onto_social", _bathroom_onto_social),
    Signal("bedroom_door_onto_social", _bedroom_onto_social),
    Signal("entry_sightline_to_private", _entry_sightline),
    Signal("master_ensuite", _master_ensuite),
]


# --- Layout flow -------------------------------------------------------------


def _kitchen_dining(ctx: PlanContext) -> Outcome:
    kitchens = ctx.spaces_of_type("kitchen")
    dinings = ctx.spaces_of_type("dining")
    if not kitchens or not dinings:
        return unresolved("this level has no kitchen and dining pair to relate")
    best_kind: set[str] = set()
    best_distance: int | None = None
    for kitchen in kitchens:
        for dining in dinings:
            best_kind |= ctx.graph.kinds_between(kitchen.id, dining.id)
            distance = ctx.graph.distance(kitchen.id, dining.id)
            if distance is not None and (best_distance is None or distance < best_distance):
                best_distance = distance
    if best_kind & {"open_boundary", "cased_opening"}:
        return Outcome("open", 10.0, "the kitchen opens directly to the dining area")
    if best_distance is None:
        return unresolved("no route between kitchen and dining exists in the extracted topology")
    if best_distance >= 3:
        return Outcome(best_distance, -10.0, "the kitchen is a long way from the dining area")
    return Outcome(best_distance, 0.0, "the kitchen and dining area are close but separated")


def _entry_buffered(ctx: PlanContext) -> Outcome:
    entry = ctx.entry_space_id("front")
    if entry is None:
        return unresolved("no front entry was identified")
    space = ctx.by_id.get(entry)
    buffered = bool(space and space.zone == "circulation")
    return Outcome(
        buffered,
        8.0 if buffered else 0.0,
        "the front door opens into a foyer or hall before the social rooms"
        if buffered
        else "the front door is not buffered by a foyer or hall",
    )


def _entry_into_living(ctx: PlanContext) -> Outcome:
    entry = ctx.entry_space_id("front")
    if entry is None:
        return unresolved("no front entry was identified")
    space = ctx.by_id.get(entry)
    direct = bool(space and space.type == "living")
    return Outcome(
        direct,
        -10.0 if direct else 0.0,
        "the front door opens straight into the living room"
        if direct
        else "the front door does not open straight into the living room",
    )


def _service_entry_to_kitchen(ctx: PlanContext) -> Outcome:
    kitchens = ctx.spaces_of_type("kitchen")
    if not kitchens:
        return unresolved("no kitchen on this level")
    entry = ctx.entry_space_id("garage") or ctx.entry_space_id("service")
    if entry is None:
        return unresolved("no garage or service entry was identified")
    distances = [
        d for d in (ctx.graph.distance(entry, k.id) for k in kitchens) if d is not None
    ]
    if not distances:
        return unresolved("no route from the service entry to the kitchen exists")
    nearest = min(distances)
    if nearest <= 2:
        return Outcome(nearest, 8.0, "groceries reach the kitchen in a couple of steps")
    return Outcome(nearest, 0.0, "the service entry is a long way from the kitchen")


def _shared_bathroom_reachable(ctx: PlanContext) -> Outcome:
    bathrooms = ctx.spaces_of_type("bathroom")
    if not bathrooms:
        return unresolved("no bathrooms on this level")
    anchor = _anchor(ctx)
    if anchor is None:
        return unresolved("no entry or circulation space to measure reachability from")
    bedroom_ids = set(ctx.derived.bedroom_ids)
    reachable = any(
        ctx.graph.shortest_path(anchor, b.id, exclude=bedroom_ids) is not None
        for b in bathrooms
        if b.id != anchor
    )
    return Outcome(
        reachable,
        6.0 if reachable else -12.0,
        "a bathroom is reachable without crossing a bedroom"
        if reachable
        else "every bathroom requires crossing a bedroom to reach",
    )


def _bedroom_pass_through(ctx: PlanContext) -> Outcome:
    anchor = _anchor(ctx)
    if anchor is None:
        return unresolved("no entry or circulation space to measure routes from")
    if not ctx.derived.bedroom_ids:
        return Outcome(0, 0.0, "no bedrooms on this level")
    count = sum(
        1
        for bedroom in ctx.derived.bedroom_ids
        if bedroom != anchor and ctx.graph.pass_through_rooms(anchor, bedroom, ctx.zone_of)
    )
    return Outcome(count, -6.0 * count, f"{count} bedroom(s) are reached by passing through another room")


def _laundry_placement(ctx: PlanContext) -> Outcome:
    laundries = ctx.spaces_of_type("laundry")
    if not laundries:
        return unresolved("no laundry on this level")
    service_entry = ctx.entry_space_id("service") or ctx.entry_space_id("garage")
    bedroom_ids = set(ctx.derived.bedroom_ids)
    for laundry in laundries:
        neighbours = set(ctx.graph.neighbours(laundry.id))
        if neighbours & bedroom_ids or (service_entry and service_entry in neighbours):
            return Outcome(
                laundry.id, 4.0, "the laundry sits beside the bedrooms or the service entry"
            )
        for neighbour in neighbours:
            near = ctx.by_id.get(neighbour)
            if near and near.zone == "circulation" and set(ctx.graph.neighbours(neighbour)) & bedroom_ids:
                return Outcome(
                    laundry.id, 4.0, "the laundry opens off the circulation serving the bedrooms"
                )
    return Outcome(None, 0.0, "the laundry is not adjacent to the bedroom wing or a service entry")


LAYOUT_FLOW = [
    Signal("kitchen_to_dining", _kitchen_dining),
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
        return unresolved("no openings were extracted, so convertible rooms cannot be identified")
    if ctx.derived.dimension_coverage in (None, 0.0) and not ctx.derived.convertible_room_ids:
        return unresolved("no printed areas, so room size cannot be checked against the threshold")
    count = len(ctx.derived.convertible_room_ids)
    if count >= 2:
        return Outcome(count, 12.0, f"{count} rooms could take another use")
    if count == 1:
        return Outcome(count, 5.0, "one room could take another use")
    return Outcome(count, -12.0, "no room could readily take another use")


def _bath_bed_ratio(ctx: PlanContext) -> Outcome:
    beds = len(ctx.derived.bedroom_ids)
    baths = len(ctx.derived.bathroom_ids)
    if beds == 0:
        return unresolved("no bedrooms on this level")
    ratio = round(baths / beds, 3)
    if ratio >= 0.75:
        return Outcome(ratio, 6.0, "bathroom provision is generous for the bedroom count")
    if ratio <= 0.34:
        return Outcome(ratio, -8.0, "bathroom provision is thin for the bedroom count")
    return Outcome(ratio, 0.0, "bathroom provision is adequate for the bedroom count")


def _open_social_zone(ctx: PlanContext) -> Outcome:
    if not _topology_known(ctx):
        return unresolved("no openings were extracted")
    present = bool(ctx.derived.open_social_group_ids)
    return Outcome(
        ctx.derived.open_social_group_ids,
        6.0 if present else 0.0,
        "two or more social spaces flow together as one zone"
        if present
        else "the social spaces are separated by walls",
    )


def _covered_outdoor(ctx: PlanContext) -> Outcome:
    outdoor = [s for s in ctx.derived.spaces if s.type in COVERED_OUTDOOR_TYPES]
    if not outdoor:
        return Outcome(False, 0.0, "no covered outdoor space on this level")
    sized = [s for s in outdoor if s.dimension.area_sqm is not None]
    if not sized:
        return unresolved("outdoor space is drawn but carries no printed dimension")
    largest = max(s.dimension.area_sqm or 0.0 for s in sized)
    qualifies = largest >= COVERED_OUTDOOR_MIN_SQM
    return Outcome(
        largest,
        6.0 if qualifies else 0.0,
        "there is a usable covered outdoor room" if qualifies else "the covered outdoor space is small",
    )


def _bedroom_count(ctx: PlanContext) -> Outcome:
    count = len(ctx.derived.bedroom_ids)
    if count >= 3:
        return Outcome(count, 5.0, f"{count} bedrooms give the plan room to change use")
    return Outcome(count, 0.0, f"{count} bedroom(s) limit how the plan can be re-purposed")


ADAPTABILITY = [
    Signal("convertible_rooms", _convertible_rooms),
    Signal("bathrooms_per_bedroom", _bath_bed_ratio),
    Signal("open_social_zone", _open_social_zone),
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
