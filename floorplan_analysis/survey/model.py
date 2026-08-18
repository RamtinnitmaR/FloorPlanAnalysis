"""The survey draft: what a person answers while walking through a house.

This is the human side of the extraction schemas. Where `schemas.PassA` records
what a model read off a drawing, `SurveyDraft` records what a visitor said out
loud, and `compile.py` turns one into the other.

Two differences from the extraction schemas earn this a separate model rather
than reusing them directly:

  - **Provenance.** `Dimension.source` is only `printed|absent`, because a plan
    either prints a number or it does not. A person, though, can pace a room,
    read a figure off an listing, or guess — and those are not equally
    trustworthy. Keeping provenance here lets the report caveat an apportioned
    figure without widening the extraction vocabulary.
  - **No geometry.** The visitor never draws, so there are no bounding boxes and
    no coordinates. Scoring never reads them either; `layout.py` invents them
    later purely so something can be rendered.

Sizes are metres here rather than the millimetres the parser works in: it is
what a person says, and the one conversion happens in `measure.py`.
"""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from ..schemas import (
    EntryRole,
    Fixture,
    Level,
    OpeningKind,
    SpaceType,
    StairDirection,
    Strict,
    Wall,
)

# How a number got into the draft. Only `measured` is a fact about the building;
# the rest carry increasing amounts of the visitor's own judgement, and the
# checklist and report both surface which is which.
Provenance = Literal["measured", "paced", "apportioned", "estimated", "unknown"]

PropertyType = Literal["apartment", "villa"]


class WindowGroup(Strict):
    """Windows in one wall of one room, as counted by eye."""

    wall: Wall
    count: int


class SurveySpace(Strict):
    id: str
    type: SpaceType
    # The Persian label. Left null when the visitor accepted the default for the
    # type, in which case `compile` fills it from `fa.SPACE_TYPE` — a surveyed
    # space always ends up labelled, unlike a space read off an unlabelled plan.
    label: str | None = None

    width_m: float | None = None
    length_m: float | None = None
    area_sqm: float | None = None
    provenance: Provenance = "unknown"

    exterior_walls: list[Wall] = Field(default_factory=list)
    windows: list[WindowGroup] = Field(default_factory=list)
    fixtures: list[Fixture] = Field(default_factory=list)

    # Answered once, at the end of the walk-through. Without it the privacy
    # category is dropped entirely, so the wizard refuses to finish without it.
    is_master: bool = False

    # True once the visitor has actually answered the window question for this
    # space. Distinct from "no windows": an unanswered room and a windowless one
    # produce the same empty list but mean opposite things, and only the former
    # is something the checklist should send them back for.
    envelope_checked: bool = False

    @property
    def has_size(self) -> bool:
        return self.area_sqm is not None or (
            self.width_m is not None and self.length_m is not None
        )


class SurveyConnection(Strict):
    """How two spaces join, in the direction the visitor walked it."""

    from_id: str
    to_id: str
    kind: OpeningKind


class LayoutHint(Strict):
    """A room the visitor wants held against a particular outer wall.

    The dissection decides where rooms go, and it gets it wrong in ways only a
    person who has been in the flat can see — most often by putting a room with
    a south window somewhere that never reaches the south edge, so the window
    cannot be drawn at all. A hint is a constraint on the drawing, never on the
    survey: it moves rectangles, and changes no scored fact.
    """

    space_id: str
    wall: Wall


class SurveyEntry(Strict):
    space_id: str
    role: EntryRole


class SurveyStair(Strict):
    id: str
    adjacent_space_id: str
    direction: StairDirection = "unknown"
    enclosed: bool | None = None


class SurveyLevelChange(Strict):
    location: str
    step_count: int | None = None


class SurveyDraft(Strict):
    """One visit to one floor of one property."""

    property_type: PropertyType = "apartment"
    level: Level = "main"

    # The متراژ from the listing, if there was one. Never used as a room size
    # directly — `measure.apportion` only proposes figures from it, which the
    # visitor then confirms one at a time.
    listing_area_sqm: float | None = None

    # Whether the visitor established which way is north (by compass or by
    # knowing the building). False leaves the pipeline on its "top of the sheet
    # is north" assumption, and the report says so.
    north_known: bool = False

    # Metres per pace, from the calibration step. Null until they pace something.
    step_length_m: float | None = None

    spaces: list[SurveySpace] = Field(default_factory=list)
    connections: list[SurveyConnection] = Field(default_factory=list)
    entries: list[SurveyEntry] = Field(default_factory=list)

    # Drawing-only corrections from `fpa survey adjust`. Nothing here reaches
    # scoring — `compile.py` does not read them.
    layout_hints: list[LayoutHint] = Field(default_factory=list)
    stairs: list[SurveyStair] = Field(default_factory=list)
    level_changes: list[SurveyLevelChange] = Field(default_factory=list)

    # Free-text, shown back in the report. Where "the third bedroom smelled of
    # damp" goes — nothing scores it, but the visitor wanted to write it down.
    notes: str | None = None

    # --- lookups -------------------------------------------------------------

    def by_id(self, space_id: str) -> SurveySpace | None:
        for space in self.spaces:
            if space.id == space_id:
                return space
        return None

    def of_type(self, *types: str) -> list[SurveySpace]:
        wanted = set(types)
        return [s for s in self.spaces if s.type in wanted]

    def entry_id(self, role: str) -> str | None:
        for entry in self.entries:
            if entry.role == role:
                return entry.space_id
        return None

    def next_space_id(self) -> str:
        """Sequential ids in the same s01, s02 form Pass A uses."""
        return f"s{len(self.spaces) + 1:02d}"
