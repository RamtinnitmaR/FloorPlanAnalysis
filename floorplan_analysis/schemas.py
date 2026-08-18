"""Strict schemas for the three extraction passes and everything derived from them.

Each pass gets its own narrow model. The enums are closed on purpose: an
off-spec value fails at parse time rather than flowing into scoring and
producing a plausible-looking wrong number.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

# --- Closed vocabularies -----------------------------------------------------

Level = Literal["main", "upper", "lower", "unknown"]
UnitSystem = Literal["imperial", "metric", "mixed", "unknown"]
Legibility = Literal["high", "medium", "low"]

# `reception`, `toilet`, `storage` and `balcony` are the Iranian-plan additions.
# A پذیرایی is not a نشیمن, a سرویس بهداشتی is not a حمام, and an انباری is not
# a closet — collapsing any of those pairs loses the distinction the scoring
# rules below actually key off.
SpaceType = Literal[
    "bedroom", "bathroom", "toilet", "kitchen", "dining", "living", "reception",
    "closet", "storage", "pantry", "laundry", "foyer", "hall", "stair", "garage",
    "porch", "terrace", "balcony", "utility", "office", "unlabelled", "other",
]

OpeningKind = Literal[
    "swing_door", "sliding_door", "pocket_door", "cased_opening",
    "open_boundary", "exterior_door",
]

EntryRole = Literal["front", "garage", "service", "outdoor"]
StairDirection = Literal["up", "down", "unknown"]
ExteriorOpeningKind = Literal["window", "sliding", "door", "unknown"]
Wall = Literal["north", "south", "east", "west"]
Fixture = Literal["island", "fireplace", "built_in_seat", "desk", "wardrobe", "other"]

Zone = Literal["private", "social", "service", "circulation"]
DimensionSource = Literal["printed", "absent"]

# The zone map from spec section 2. Types not listed here have no zone.
# A پذیرایی is social like a نشیمن; a سرویس بهداشتی is private like a حمام; an
# انباری is service like a pantry. Outdoor types (terrace, balcony, porch) stay
# unzoned, since they are not part of the internal circulation.
ZONE_OF: dict[str, Zone] = {
    "bedroom": "private", "bathroom": "private", "toilet": "private",
    "closet": "private",
    "living": "social", "dining": "social", "kitchen": "social",
    "reception": "social",
    "laundry": "service", "garage": "service", "utility": "service",
    "pantry": "service", "storage": "service",
    "foyer": "circulation", "hall": "circulation", "stair": "circulation",
}

HABITABLE_TYPES: frozenset[str] = frozenset(
    {"bedroom", "kitchen", "dining", "living", "reception", "office"}
)

# Types that count as دستشویی/حمام provision. A توالت is half a bathroom for
# ratio purposes: it serves guests but not the household's daily needs.
BATHING_TYPES: frozenset[str] = frozenset({"bathroom"})
TOILET_TYPES: frozenset[str] = frozenset({"toilet"})

# Openings a person can actually pass through. `open_boundary` counts as a
# connection for graph purposes but is kept distinct because it means the two
# zones read as one space, which matters for both flow and privacy.
TRAVERSABLE_KINDS: frozenset[str] = frozenset(
    {"swing_door", "sliding_door", "pocket_door", "cased_opening",
     "open_boundary", "exterior_door"}
)

# Openings with a door leaf between the spaces. Used for privacy signals, where
# a cased opening or open boundary is not equivalent to a door.
DOORED_KINDS: frozenset[str] = frozenset(
    {"swing_door", "sliding_door", "pocket_door", "exterior_door"}
)


class Strict(BaseModel):
    """Base for every extracted model: unknown keys are an error, not a shrug."""

    model_config = ConfigDict(extra="forbid", populate_by_name=True)


# --- Pass A: inventory -------------------------------------------------------


class BBox(Strict):
    """Normalised image-space bounds, 0-1, origin top-left.

    Not in the spec's Pass A schema, but the spec's own tiling strategy ("crop
    each detected room region at 2x") needs somewhere to crop. Kept as four
    named floats rather than an array because JSON-schema array length
    constraints are not supported by structured outputs.
    """

    x0: float
    y0: float
    x1: float
    y1: float

    def padded(self, pad: float) -> "BBox":
        return BBox(
            x0=max(0.0, self.x0 - pad),
            y0=max(0.0, self.y0 - pad),
            x1=min(1.0, self.x1 + pad),
            y1=min(1.0, self.y1 + pad),
        )

    def is_degenerate(self) -> bool:
        return self.x1 <= self.x0 or self.y1 <= self.y0


class StatedArea(Strict):
    text: str | None
    value_sqm: float | None


class PlanInfo(Strict):
    level: Level
    unit_system: UnitSystem
    printed_overall_dimensions: list[str]
    stated_total_area: StatedArea
    north_arrow_present: bool
    label_legibility: Legibility


class SpaceInventory(Strict):
    id: str
    label_verbatim: str | None
    type: SpaceType
    dimension_text: str | None
    ceiling_note: str | None
    confidence: float
    bbox: BBox


class PassA(Strict):
    plan: PlanInfo
    spaces: list[SpaceInventory]


class SpaceRefinement(Strict):
    """What the 2x crop pass re-reads. Deliberately narrower than Pass A."""

    id: str
    label_verbatim: str | None
    dimension_text: str | None
    ceiling_note: str | None
    confidence: float


# --- Pass B: topology --------------------------------------------------------


class Opening(Strict):
    # `from` is a Python keyword, so the field is aliased for the wire format.
    from_: str = Field(alias="from")
    to: str
    kind: OpeningKind
    confidence: float


class ExteriorEntry(Strict):
    space_id: str
    role: EntryRole


class Stair(Strict):
    id: str
    adjacent_space_id: str
    direction: StairDirection
    enclosed: bool | None


class LevelChange(Strict):
    location: str
    step_count: int | None


class PassB(Strict):
    openings: list[Opening]
    exterior_entries: list[ExteriorEntry]
    stairs: list[Stair]
    level_changes: list[LevelChange]


# --- Pass C: envelope & fixtures --------------------------------------------


class ExteriorOpening(Strict):
    wall: Wall
    kind: ExteriorOpeningKind
    count: int


class SpaceEnvelope(Strict):
    id: str
    exterior_walls: list[Wall]
    openings_to_outside: list[ExteriorOpening]
    fixtures: list[Fixture]


class PassC(Strict):
    spaces: list[SpaceEnvelope]


# --- Pre-flight gate ---------------------------------------------------------


class Preflight(Strict):
    is_labelled_floor_plan: bool
    visible_text_regions: Literal["none", "few", "many"]
    level_guess: Level
    notes: str | None


# --- Normalizer output -------------------------------------------------------


class Dimension(Strict):
    width_mm: int | None
    length_mm: int | None
    area_sqm: float | None
    source: DimensionSource


# --- Ingest ------------------------------------------------------------------


class IngestFinding(Strict):
    """A precondition result. Structured because section 5 rule 3 requires these
    to appear as report lines, not to be swallowed as log noise."""

    code: str
    severity: Literal["reject", "warn"]
    message: str


class ImageMeta(Strict):
    sha256: str
    original_width: int
    original_height: int
    working_width: int
    working_height: int
    long_edge_px: int
    aspect_ratio: float


# --- Derived (spec section 2) ------------------------------------------------


class SpaceDerived(Strict):
    """One space with everything the scorers need already resolved."""

    id: str
    label_verbatim: str | None
    type: SpaceType
    zone: Zone | None
    dimension: Dimension
    exterior_walls: list[Wall]
    exterior_opening_count: int
    exterior_opening_walls: list[Wall]
    fixtures: list[Fixture]
    has_door: bool
    is_habitable: bool


class Derived(Strict):
    spaces: list[SpaceDerived]
    habitable_ids: list[str]
    daylit_ratio: float | None
    dual_aspect_ratio: float | None
    dimension_coverage: float | None
    storage_per_bedroom: float | None
    convertible_room_ids: list[str]
    bedroom_ids: list[str]
    bathroom_ids: list[str]
    toilet_ids: list[str]
    reception_ids: list[str]
    circulation_ratio: float | None
    # Share of habitable rooms with an opening on the southern wall — the
    # واحد جنوبی question. None when no envelope data resolved.
    south_facing_ratio: float | None
    smallest_bedroom_sqm: float | None
    largest_bedroom_sqm: float | None
    bedroom_area_spread: float | None
    master_id: str | None
    open_social_group_ids: list[str]
    dead_end_corridor_ids: list[str]
    null_reasons: dict[str, str]


# --- Scoring -----------------------------------------------------------------

CategoryName = Literal[
    "natural_light", "space_efficiency", "privacy", "layout_flow", "adaptability"
]


class SignalResult(Strict):
    name: str
    value: Any | None
    resolved: bool
    delta: float
    note: str | None


class CategoryScore(Strict):
    category: CategoryName
    score: float | None
    status: Literal["scored", "insufficient_data"]
    coverage: float
    signals: list[SignalResult]
    capped_at: float | None


class OverallScore(Strict):
    score: float | None
    band: str | None
    categories_used: list[CategoryName]


# --- Household fit (spec section 4) -----------------------------------------


class Child(Strict):
    age_band: str


class Profile(Strict):
    adults: int = 1
    children: list[Child] = Field(default_factory=list)
    works_from_home: Literal["sometimes", "always", "never"] = "never"
    cooking: Literal["daily", "occasional", "rare"] = "occasional"
    hosts_overnight: Literal["often", "rarely", "never"] = "never"
    # مهمان‌داری روزانه: hosting that does not involve an overnight stay is the
    # common case in an Iranian household and asks different things of a plan —
    # a پذیرایی that seats a group, a سرویس مهمان reachable without crossing the
    # bedrooms, a kitchen that can serve it.
    hosts_guests: Literal["often", "sometimes", "rarely"] = "sometimes"
    step_free_required: bool = False
    aging_in_place: bool = False


class SubScore(Strict):
    name: str
    score: float
    findings: list[str]
    # Findings that cost points. Kept separate from `findings` because the
    # priority list must surface what is wrong, not whatever happened to be
    # recorded first.
    concerns: list[str] = Field(default_factory=list)
    caveats: list[str]


class PriorityFinding(Strict):
    rank: int
    source: str
    priority: float
    text: str


class HouseholdFit(Strict):
    score: float | None
    band: str | None
    weights: dict[str, float]
    sub_scores: list[SubScore]
    priorities: list[PriorityFinding]
    rule_conflict: str | None


# --- Report ------------------------------------------------------------------


class PassMeta(Strict):
    name: str
    model: str
    latency_s: float
    input_tokens: int
    output_tokens: int
    # Caching is implicit, so there is a read count but nothing to charge for
    # writing one. Thinking tokens are the other half of what a pass costs.
    cache_read_tokens: int
    thinking_tokens: int


class RunMeta(Strict):
    passes: list[PassMeta]
    dimension_parse_failures: list[str]
    total_latency_s: float
    orientation_assumption: str


class Report(Strict):
    sha256: str
    image: ImageMeta
    ingest_findings: list[IngestFinding]
    plan: PlanInfo
    derived: Derived
    categories: list[CategoryScore]
    overall: OverallScore
    household_fit: HouseholdFit | None
    null_findings: list[str]
    narrative: str | None
    narrative_validation: dict[str, Any] | None
    meta: RunMeta
