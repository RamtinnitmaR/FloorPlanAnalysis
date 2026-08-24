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
from . import checklist, questions, script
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


# --- filling a space ---------------------------------------------------------


def _fill_space(ui: Frontend, draft: SurveyDraft, space: SurveySpace) -> None:
    """Ask everything this space still owes, in the order `questions` lists it.

    The set of questions, and what each answer does, is not decided here — it
    comes from `questions.outstanding`, which the canvas frontend also reads.
    All this adds is the terminal's insistence on a fixed order and on asking
    each thing once: a skipped question stays outstanding, and re-asking it in a
    loop is not what a person walking a flat wants.
    """
    asked: set[str] = set()
    while True:
        pending = [
            group
            for group in questions.outstanding(draft, space.id)
            if group.id not in asked
        ]
        if not pending:
            return
        asked.add(pending[0].id)
        questions.ask(ui, pending[0], draft, space.id)


# --- the walk-through --------------------------------------------------------


def _preamble(ui: Frontend, draft: SurveyDraft) -> None:
    for group in (questions.PROPERTY, questions.LISTING, questions.NORTH):
        questions.ask(ui, group, draft, None)


def _add_space(
    ui: Frontend, draft: SurveyDraft, choice_value: str,
    *, from_id: str | None = None, opening: str | None = None,
) -> SurveySpace:
    label = None
    if questions.needs_label(draft, choice_value):
        label = ui.text(
            script.Q_SPACE_LABEL.format(
                type=fa.SPACE_TYPE.get(script.space_type_of(choice_value), "")
            )
        )
    return questions.add_space(
        draft, choice_value, from_id=from_id, opening=opening, label=label
    )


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
    _fill_space(ui, draft, space)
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

        _fill_space(ui, draft, space)

        previous = space


def _closing(ui: Frontend, draft: SurveyDraft) -> None:
    # The master question, and the single-bedroom shortcut, both come from
    # `questions.plan_level` so the canvas cannot end up with a different rule
    # about when it is owed.
    questions.settle(draft)
    for group in questions.plan_level(draft):
        questions.ask(ui, group, draft, None)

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
