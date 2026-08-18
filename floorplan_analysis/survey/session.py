"""The walk-through itself: the order of questions and what each answer means.

The flow follows the route a person actually takes — in at the front door, room
by room, then the handful of questions that only make sense once the whole floor
has been seen. It is written against a `Frontend` protocol rather than against
`input()` so that the web layer can drive exactly this flow later without the
question order or the branching being reimplemented on the other side.

Nothing here prints. Nothing here reads stdin. `cliui.py` is one implementation
of the protocol; a browser is another.
"""

from __future__ import annotations

from typing import Callable, Protocol

from .. import fa
from . import checklist, measure, script
from .model import (
    SurveyConnection,
    SurveyDraft,
    SurveyEntry,
    SurveyLevelChange,
    SurveySpace,
    SurveyStair,
    WindowGroup,
)
from .script import Choice

# The sentinel the room loop watches for. Not a space type, so it cannot collide
# with a real answer.
DONE = "__done__"


class Frontend(Protocol):
    """Everything the flow needs from whatever is talking to the person."""

    def choose(
        self, question: str, choices: tuple[Choice, ...], *, skip: str | None = None
    ) -> str | None:
        """One option, or None when `skip` was offered and taken."""

    def choose_many(
        self, question: str, choices: tuple[Choice, ...]
    ) -> list[str]:
        """Zero or more options."""

    def confirm(self, question: str, *, default: bool | None = None) -> bool | None:
        """Yes, no, or None when skipped."""

    def number(
        self,
        question: str,
        *,
        minimum: float = 0.0,
        maximum: float | None = None,
        skip: bool = True,
    ) -> float | None:
        """A number, or None when skipped."""

    def text(self, question: str, *, skip: bool = True) -> str | None:
        """Free text, or None when skipped."""

    def say(self, message: str, *, kind: str = "info") -> None:
        """Show something that is not a question."""


# --- measurement -------------------------------------------------------------


def _calibrate_stride(ui: Frontend, draft: SurveyDraft) -> float | None:
    """Establish metres per pace once, the first time pacing is chosen."""
    if draft.step_length_m is not None:
        return draft.step_length_m

    height = ui.number(script.Q_HEIGHT, minimum=100, maximum=230)
    if height is not None:
        try:
            draft.step_length_m = measure.stride_from_height(height)
        except measure.CalibrationError as exc:
            ui.say(str(exc), kind="warning")

    if draft.step_length_m is None:
        distance = ui.number(script.Q_WALK_DISTANCE, minimum=0.5, maximum=50)
        paces = ui.number(script.Q_WALK_PACES, minimum=1, maximum=200)
        if distance is not None and paces is not None:
            try:
                draft.step_length_m = measure.stride_from_walk(distance, int(paces))
            except measure.CalibrationError as exc:
                ui.say(str(exc), kind="warning")

    if draft.step_length_m is not None:
        ui.say(
            f"طول قدم شما {fa.num(draft.step_length_m, 2)} متر در نظر گرفته شد.",
            kind="ok",
        )
    return draft.step_length_m


def _measure_space(ui: Frontend, draft: SurveyDraft, space: SurveySpace) -> None:
    """Fill in one space's size by whichever method the visitor picks."""
    name = fa.space_name(space.label, space.type)
    method = ui.choose(
        script.Q_MEASURE_HOW.format(space=name), script.MEASURE_CHOICES
    )
    if method in (None, "skip"):
        return

    if method == "paced":
        stride = _calibrate_stride(ui, draft)
        if stride is None:
            ui.say("بدون طول قدم نمی‌شود از قدم استفاده کرد.", kind="warning")
            return
        width = ui.number(script.Q_PACES_WIDTH.format(space=name), minimum=1, maximum=100)
        length = ui.number(script.Q_PACES_LENGTH.format(space=name), minimum=1, maximum=100)
        if width is None or length is None:
            return
        space.width_m = measure.paces_to_m(width, stride)
        space.length_m = measure.paces_to_m(length, stride)
        space.provenance = "paced"

    elif method == "measured":
        width = ui.number(script.Q_METRES_WIDTH.format(space=name), minimum=0.3, maximum=60)
        length = ui.number(script.Q_METRES_LENGTH.format(space=name), minimum=0.3, maximum=60)
        if width is None or length is None:
            return
        space.width_m, space.length_m = round(width, 2), round(length, 2)
        space.provenance = "measured"

    elif method == "estimated":
        area = ui.number(script.Q_AREA.format(space=name), minimum=0.5, maximum=500)
        if area is None:
            return
        space.area_sqm = round(area, 1)
        space.provenance = "estimated"

    elif method == "apportioned":
        if draft.listing_area_sqm is None:
            ui.say("متراژ آگهی را وارد نکرده‌اید، پس نمی‌شود تقسیمش کرد.", kind="warning")
            return
        # Proposed against every space recorded so far, so the share reflects
        # what the flat actually turned out to contain rather than a guess made
        # before the walk-through started.
        proposal = measure.apportion(
            draft.listing_area_sqm, [s.type for s in draft.spaces]
        )
        index = str(draft.spaces.index(space))
        suggested = proposal.get(index)
        if suggested is None:
            return
        # Confirmed by a human before it is recorded — an unconfirmed apportioned
        # figure would be exactly the invented dimension the pipeline refuses to
        # produce anywhere else.
        if ui.confirm(
            script.Q_APPORTION_CONFIRM.format(space=name, area=fa.num(suggested)),
            default=True,
        ):
            space.area_sqm = suggested
            space.provenance = "apportioned"
        else:
            corrected = ui.number(script.Q_AREA.format(space=name), minimum=0.5, maximum=500)
            if corrected is not None:
                space.area_sqm = round(corrected, 1)
                space.provenance = "estimated"


# --- envelope ----------------------------------------------------------------


def _envelope_for(ui: Frontend, space: SurveySpace) -> None:
    """Windows and built-ins. Always marks the space as asked about."""
    name = fa.space_name(space.label, space.type)

    has_window = ui.confirm(script.Q_HAS_WINDOW.format(space=name))
    if has_window is None:
        return  # skipped entirely: leave `envelope_checked` false
    space.envelope_checked = True

    if has_window:
        walls = ui.choose_many(script.Q_WINDOW_WALL, script.WALL_CHOICES)
        for wall in walls:
            count = ui.number(
                script.Q_WINDOW_COUNT.format(wall=fa.WALL.get(wall, wall)),
                minimum=1,
                maximum=20,
                skip=False,
            )
            space.windows.append(WindowGroup(wall=wall, count=int(count or 1)))
        # A wall with a window in it is by definition an exterior wall; asking
        # separately would be asking the same question twice.
        space.exterior_walls = sorted({w.wall for w in space.windows})

    if space.type == "kitchen":
        if ui.confirm(script.Q_ISLAND, default=False):
            space.fixtures.append("island")
    elif space.type in {"bedroom", "closet"}:
        if ui.confirm(script.Q_WARDROBE.format(space=name), default=False):
            space.fixtures.append("wardrobe")


# --- the walk-through --------------------------------------------------------


def _preamble(ui: Frontend, draft: SurveyDraft) -> None:
    property_type = ui.choose(script.Q_PROPERTY, script.PROPERTY_CHOICES)
    if property_type:
        draft.property_type = property_type

    if draft.property_type == "villa":
        level = ui.choose(script.Q_LEVEL, script.LEVEL_CHOICES)
        if level:
            draft.level = level

    listing = ui.number(script.Q_LISTING_AREA, minimum=10, maximum=2000)
    if listing is not None:
        draft.listing_area_sqm = round(listing, 1)

    north = ui.confirm(script.Q_NORTH, default=True)
    draft.north_known = bool(north)


def _add_space(
    ui: Frontend, draft: SurveyDraft, choice_value: str
) -> SurveySpace:
    space_type = script.space_type_of(choice_value)
    space = SurveySpace(id=draft.next_space_id(), type=space_type)

    # Only worth asking once there are two of a kind. Asking for every room
    # costs a prompt each and is almost always skipped — and until there is a
    # second bedroom, "اتاق خواب" tells the reader everything the label would.
    if draft.of_type(space_type):
        label = ui.text(script.Q_SPACE_LABEL.format(type=fa.SPACE_TYPE.get(space_type, "")))
        if label:
            space.label = label

    draft.spaces.append(space)
    return space


def _entry(ui: Frontend, draft: SurveyDraft) -> SurveySpace | None:
    choice = ui.choose(script.Q_ENTRY_LANDS, script.SPACE_CHOICES)
    if choice is None:
        return None
    space = _add_space(ui, draft, choice)
    draft.entries.append(SurveyEntry(space_id=space.id, role="front"))

    if space.type in {"living", "reception"}:
        # Said now, while they can still notice a هشتی they walked past: this
        # single answer swings three layout signals.
        ui.say(
            "در ورودی که مستقیم به فضای جمعی باز شود معمولاً امتیاز روانی پلان "
            "را کم می‌کند. اگر پیش از آن فضای کوچکی مثل هشتی هست، آن را ثبت کنید.",
            kind="warning",
        )

    # The entry is a space like any other: it counts in `dimension_coverage` and
    # its windows count in the envelope. Asking the loop's questions here too
    # keeps it from being the one room nobody is ever asked about.
    _measure_space(ui, draft, space)
    _envelope_for(ui, space)
    return space


def _space_loop(ui: Frontend, draft: SurveyDraft, previous: SurveySpace | None) -> None:
    done = Choice(DONE, "تمام — همه‌ی فضاها را دیده‌ام")

    while True:
        choice = ui.choose(script.Q_NEXT_SPACE, script.SPACE_CHOICES + (done,))
        if choice in (None, DONE):
            return

        space = _add_space(ui, draft, choice)

        # How they got in. Recorded from wherever they were standing, which is
        # what makes the graph come out of a walk rather than out of a diagram.
        source = previous
        if previous is None or len(draft.spaces) > 2:
            others = tuple(
                Choice(s.id, fa.space_name(s.label, s.type))
                for s in draft.spaces
                if s.id != space.id
            )
            if others:
                picked = ui.choose(script.Q_CONNECTS_FROM, others)
                source = draft.by_id(picked) if picked else previous

        if source is not None:
            kind = ui.choose(
                script.Q_HOW_ENTERED.format(
                    previous=fa.space_name(source.label, source.type)
                ),
                script.OPENING_CHOICES,
            )
            if kind:
                draft.connections.append(
                    SurveyConnection(from_id=source.id, to_id=space.id, kind=kind)
                )

        _measure_space(ui, draft, space)
        _envelope_for(ui, space)

        previous = space


def _closing(ui: Frontend, draft: SurveyDraft) -> None:
    bedrooms = draft.of_type("bedroom")
    if len(bedrooms) == 1:
        bedrooms[0].is_master = True
    elif bedrooms and not any(b.is_master for b in bedrooms):
        options = tuple(
            Choice(b.id, fa.space_name(b.label, b.type)) for b in bedrooms
        )
        # No skip offered: this is the one answer that costs a whole category.
        picked = ui.choose(script.Q_WHICH_MASTER, options)
        if picked and (master := draft.by_id(picked)):
            master.is_master = True

    if draft.property_type == "villa" or draft.of_type("stair"):
        if ui.confirm(script.Q_HAS_STAIRS, default=False):
            adjacent = draft.spaces[0].id
            direction = ui.choose(
                script.Q_STAIR_DIRECTION, script.STAIR_DIRECTION_CHOICES
            )
            draft.stairs.append(
                SurveyStair(
                    id=f"st{len(draft.stairs) + 1:02d}",
                    adjacent_space_id=adjacent,
                    direction=direction or "unknown",
                )
            )

    where = ui.text(script.Q_LEVEL_CHANGE)
    if where:
        draft.level_changes.append(SurveyLevelChange(location=where))

    notes = ui.text(script.Q_NOTES)
    if notes:
        draft.notes = notes


def run(
    ui: Frontend,
    draft: SurveyDraft | None = None,
    on_draft: Callable[[SurveyDraft], None] | None = None,
) -> SurveyDraft:
    """The whole walk-through. Pass a draft to carry on an interrupted visit.

    `on_draft` fires once with the draft this run will fill in, before the first
    question. A caller that only sees the return value cannot save a visit that
    was abandoned halfway — which is the normal case for the web frontend, where
    the person closes the tab.
    """
    resuming = draft is not None
    draft = draft or SurveyDraft()
    if on_draft:
        on_draft(draft)

    if not resuming:
        ui.say(script.WELCOME)
        _preamble(ui, draft)
        previous = _entry(ui, draft)
    else:
        ui.say("ادامه‌ی برداشت قبلی.")
        previous = draft.spaces[-1] if draft.spaces else None

    _space_loop(ui, draft, previous)
    _closing(ui, draft)

    gaps = checklist.check(draft)
    if gaps:
        ui.say("پیش از رفتن، این‌ها جا مانده‌اند:", kind="heading")
        ui.say(checklist.render(gaps))
    else:
        ui.say("برداشت کامل است.", kind="ok")

    return draft
