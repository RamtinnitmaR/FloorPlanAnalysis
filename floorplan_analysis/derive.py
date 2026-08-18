"""Spec section 2: the derived fields. Computed in code, never asked of a model.

Every ratio is None rather than 0.0 when its denominator is empty or its inputs
were never extracted, and the reason is recorded in `null_reasons`. The coverage
gate reads those Nones directly, so conflating "zero" with "unknown" here would
quietly defeat it.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .fa import MASTER_LABEL_HINTS
from .graph import SpaceGraph
from .normalize import DimensionLog
from .schemas import (
    DOORED_KINDS,
    HABITABLE_TYPES,
    ZONE_OF,
    Derived,
    PassA,
    PassB,
    PassC,
    SpaceDerived,
    SpaceEnvelope,
)

CONVERTIBLE_MIN_SQM = 7.0  # ~۷ مترمربع: کف فضایی که بشود کاربری‌اش را عوض کرد


@dataclass
class PlanContext:
    """Everything the scorers need, assembled once."""

    pass_a: PassA
    pass_b: PassB
    pass_c: PassC
    derived: Derived
    graph: SpaceGraph
    by_id: dict[str, SpaceDerived] = field(default_factory=dict)

    @property
    def zone_of(self) -> dict[str, str | None]:
        return {s.id: s.zone for s in self.derived.spaces}

    def spaces_of_type(self, *types: str) -> list[SpaceDerived]:
        wanted = set(types)
        return [s for s in self.derived.spaces if s.type in wanted]

    def entry_space_id(self, role: str) -> str | None:
        for entry in self.pass_b.exterior_entries:
            if entry.role == role and entry.space_id in self.by_id:
                return entry.space_id
        return None


def _ratio(numerator: int, denominator: int) -> float | None:
    if denominator <= 0:
        return None
    return round(numerator / denominator, 3)


def _pick_master(bedrooms: list[SpaceDerived]) -> str | None:
    """Which bedroom is the primary one.

    Prefer the printed label — a plan that says «اتاق خواب مستر» or MASTER SUITE
    has told us. Fall back to the largest by printed area. Return None rather
    than guessing when neither signal exists, since every privacy signal keys
    off this.
    """
    if not bedrooms:
        return None
    for space in bedrooms:
        label = (space.label_verbatim or "").lower()
        if any(hint in label for hint in MASTER_LABEL_HINTS):
            return space.id
    sized = [s for s in bedrooms if s.dimension.area_sqm is not None]
    if not sized:
        return None
    return max(sized, key=lambda s: s.dimension.area_sqm or 0.0).id


def _dead_end_corridors(ctx_graph: SpaceGraph, zone_of: dict[str, str | None]) -> list[str]:
    """Circulation spaces that exist to serve exactly one room.

    Heuristic: a circulation space with exactly one non-circulation neighbour,
    where that neighbour has no other way out. That is a corridor whose whole
    job is reaching one room.
    """
    found: list[str] = []
    for node in sorted(ctx_graph.nodes):
        if zone_of.get(node) != "circulation":
            continue
        rooms = [n for n in ctx_graph.neighbours(node) if zone_of.get(n) != "circulation"]
        if len(rooms) == 1 and ctx_graph.degree(rooms[0]) == 1:
            found.append(node)
    return found


def _open_social_groups(graph: SpaceGraph, spaces: list[SpaceDerived]) -> list[str]:
    """Ids of social spaces that flow together with no drawn wall between them."""
    social = {s.id for s in spaces if s.zone == "social"}
    seen: set[str] = set()
    grouped: list[str] = []
    for space_id in sorted(social):
        if space_id in seen:
            continue
        component = graph.component(space_id, {"open_boundary"}) & social
        seen |= component
        if len(component) >= 2:
            grouped.extend(sorted(component))
    return sorted(grouped)


def build(
    pass_a: PassA, pass_b: PassB, pass_c: PassC, dimension_log: DimensionLog | None = None
) -> PlanContext:
    log = dimension_log or DimensionLog()
    envelopes: dict[str, SpaceEnvelope] = {e.id: e for e in pass_c.spaces}

    graph = SpaceGraph.build([s.id for s in pass_a.spaces], pass_b.openings)

    spaces: list[SpaceDerived] = []
    for space in pass_a.spaces:
        envelope = envelopes.get(space.id)
        openings_out = envelope.openings_to_outside if envelope else []
        opening_walls = sorted({o.wall for o in openings_out if o.count > 0})
        has_door = any(
            kinds & DOORED_KINDS for kinds in graph.neighbours(space.id).values()
        )
        spaces.append(
            SpaceDerived(
                id=space.id,
                label_verbatim=space.label_verbatim,
                type=space.type,
                zone=ZONE_OF.get(space.type),
                dimension=log.parse(space.dimension_text, space.id),
                exterior_walls=list(envelope.exterior_walls) if envelope else [],
                exterior_opening_count=sum(o.count for o in openings_out),
                exterior_opening_walls=opening_walls,
                fixtures=list(envelope.fixtures) if envelope else [],
                has_door=has_door,
                is_habitable=space.type in HABITABLE_TYPES,
            )
        )

    by_id = {s.id: s for s in spaces}
    null_reasons: dict[str, str] = {}

    habitable = [s for s in spaces if s.is_habitable]
    bedrooms = [s for s in spaces if s.type == "bedroom"]
    bathrooms = [s for s in spaces if s.type == "bathroom"]
    toilets = [s for s in spaces if s.type == "toilet"]
    receptions = [s for s in spaces if s.type == "reception"]
    circulation = [s for s in spaces if s.zone == "circulation"]

    if not habitable:
        null_reasons["daylit_ratio"] = "هیچ فضای قابل سکونتی شناسایی نشد"
        null_reasons["dual_aspect_ratio"] = "هیچ فضای قابل سکونتی شناسایی نشد"
        null_reasons["south_facing_ratio"] = "هیچ فضای قابل سکونتی شناسایی نشد"
    if not pass_c.spaces:
        null_reasons.setdefault(
            "daylit_ratio", "برای هیچ فضایی داده‌ی پوسته‌ی بیرونی استخراج نشد"
        )
        null_reasons.setdefault(
            "south_facing_ratio", "برای هیچ فضایی داده‌ی پوسته‌ی بیرونی استخراج نشد"
        )

    daylit_ratio = _ratio(
        sum(1 for s in habitable if s.exterior_opening_count > 0), len(habitable)
    )
    dual_aspect_ratio = _ratio(
        sum(1 for s in habitable if len(s.exterior_opening_walls) >= 2), len(habitable)
    )
    # «واحد جنوبی»: سهم فضاهای اصلی که بازشوی رو به جنوب دارند.
    south_facing_ratio = (
        _ratio(sum(1 for s in habitable if "south" in s.exterior_opening_walls), len(habitable))
        if pass_c.spaces
        else None
    )

    printed = sum(1 for s in spaces if s.dimension.source == "printed")
    dimension_coverage = _ratio(printed, len(spaces))
    if not spaces:
        null_reasons["dimension_coverage"] = "هیچ فضایی شناسایی نشد"

    wardrobes = sum(1 for s in spaces if "wardrobe" in s.fixtures)
    closets = sum(1 for s in spaces if s.type == "closet")
    pantries = sum(1 for s in spaces if s.type == "pantry")
    # انباری در خانه‌ی ایرانی جای اصلی نگهداری است و هم‌ارز کمد شمرده می‌شود.
    storerooms = sum(1 for s in spaces if s.type == "storage")
    storage_per_bedroom = _ratio(
        closets + wardrobes + pantries + storerooms, len(bedrooms)
    )
    if not bedrooms:
        null_reasons["storage_per_bedroom"] = "هیچ اتاق خوابی شناسایی نشد"

    convertible = [
        s.id
        for s in spaces
        if s.has_door
        and s.exterior_opening_count > 0
        and s.dimension.area_sqm is not None
        and s.dimension.area_sqm >= CONVERTIBLE_MIN_SQM
        and s.type != "bedroom"
    ]

    bedroom_areas = [
        s.dimension.area_sqm for s in bedrooms if s.dimension.area_sqm is not None
    ]
    smallest = min(bedroom_areas) if bedroom_areas else None
    largest = max(bedroom_areas) if bedroom_areas else None
    spread = round(largest / smallest, 3) if smallest and largest and smallest > 0 else None
    if bedrooms and not bedroom_areas:
        null_reasons["bedroom_areas"] = "هیچ اتاق خوابی ابعاد چاپ‌شده نداشت"

    circulation_ratio = _ratio(len(circulation), len(spaces))

    master_id = _pick_master(bedrooms)
    if bedrooms and master_id is None:
        null_reasons["master_id"] = (
            "هیچ اتاق خوابی به‌عنوان اتاق اصلی برچسب نخورده و هیچ‌کدام هم ابعاد "
            "چاپ‌شده ندارند تا بر اساس مساحت مرتب شوند"
        )

    derived = Derived(
        spaces=spaces,
        habitable_ids=[s.id for s in habitable],
        daylit_ratio=daylit_ratio,
        dual_aspect_ratio=dual_aspect_ratio,
        dimension_coverage=dimension_coverage,
        storage_per_bedroom=storage_per_bedroom,
        convertible_room_ids=convertible,
        bedroom_ids=[s.id for s in bedrooms],
        bathroom_ids=[s.id for s in bathrooms],
        toilet_ids=[s.id for s in toilets],
        reception_ids=[s.id for s in receptions],
        circulation_ratio=circulation_ratio,
        south_facing_ratio=south_facing_ratio,
        smallest_bedroom_sqm=smallest,
        largest_bedroom_sqm=largest,
        bedroom_area_spread=spread,
        master_id=master_id,
        open_social_group_ids=_open_social_groups(graph, spaces),
        dead_end_corridor_ids=_dead_end_corridors(
            graph, {s.id: s.zone for s in spaces}
        ),
        null_reasons=null_reasons,
    )

    return PlanContext(
        pass_a=pass_a, pass_b=pass_b, pass_c=pass_c, derived=derived, graph=graph, by_id=by_id
    )
