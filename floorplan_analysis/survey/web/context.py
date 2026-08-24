"""What a canvas page is made of, without a web framework in sight.

`app.py` used to hold both of these inline, which made them unreachable from
anywhere that is not FastAPI. They are not FastAPI: one turns a submitted form
into the dict `Group.apply` expects, and the other turns a draft into the
`canvas.html` context. Both are pure functions over a `SurveyDraft`.

Kept here rather than in `survey/` proper because they are about the page — the
templates next door are their only consumer — and because this package's
`__init__` imports nothing, so reaching them costs no dependency.
"""

from __future__ import annotations

from typing import Any, Protocol

from ... import fa
from .. import checklist as checklist_mod
from .. import layout as layout_mod
from .. import questions as questions_mod
from .. import script
from ..model import SurveyDraft
from .canvas import svg


class Form(Protocol):
    """The overlap between Starlette's `FormData` and Django's `QueryDict`.

    Both spell a repeated field `getlist` and a single one `get`, which is all
    `values_from_form` ever needed of either.
    """

    def get(self, key: str, default: Any = None) -> Any: ...
    def getlist(self, key: str) -> list[Any]: ...


def values_from_form(group: questions_mod.Group, form: Form) -> dict[str, Any]:
    """One submitted form to the dict `Group.apply` expects.

    A skipped field must arrive as None: every branch in `questions.py` is
    written around that, and "" or 0 would take a real path instead.
    """
    values: dict[str, Any] = {}
    for item in group.fields:
        if item.kind == "choose_many":
            values[item.name] = form.getlist(item.name)
            continue
        raw = form.get(item.name)
        if item.kind == "confirm":
            values[item.name] = None if raw in (None, "") else raw == "yes"
        elif item.kind == "number":
            if raw in (None, ""):
                values[item.name] = None
            else:
                try:
                    values[item.name] = float(
                        fa.to_latin_digits(str(raw)).replace("٫", ".")
                    )
                except ValueError:
                    values[item.name] = None
        else:
            values[item.name] = (str(raw).strip() or None) if raw is not None else None
    return values


def canvas_context(
    draft: SurveyDraft, room: str | None, *, base: str
) -> tuple[dict[str, Any], bool]:
    """The `canvas.html` context for one draft and one selected room.

    `base` is where this draft lives — every URL in the templates is written
    against it, so the same page serves from `/p/<id>` or from anywhere else a
    host cares to mount it.

    Returns the context and whether the draft needs saving. The draft is
    mutated either way: the arrangement the solver chose is remembered on it,
    and `settle` fills in what the draft already implies. Only the first of
    those is worth a write — `settle` is idempotent, so re-deriving it on the
    next page load costs nothing and losing it costs nothing either.
    """
    plan = layout_mod.build(draft)
    # Remembered so that reopening this draft does not rearrange the flat.
    changed = bool(plan.order) and draft.layout_order != plan.order
    if changed:
        draft.layout_order = plan.order

    questions_mod.settle(draft)
    space = draft.by_id(room) if room else None
    # Windows the dissection had nowhere to put. Surfaced rather than dropped:
    # a room drawn without the window it has reads as a room with no daylight,
    # and the visitor is the only one who can fix it.
    lost = [
        (draft.by_id(space_id), wall, count)
        for space_id, wall, count in plan.undrawn_windows(draft)
    ]
    context = {
        "base": base,
        "draft": draft,
        "plan": plan,
        "svg": svg(draft, plan, space.id if space else None),
        "space": space,
        "outstanding": questions_mod.outstanding(draft, space.id) if space else [],
        "answered": questions_mod.answered(draft, space.id) if space else [],
        "doors": questions_mod.door_groups(draft, space.id) if space else [],
        "can_turn": bool(space and plan.cut_of(space.id)),
        "plan_questions": questions_mod.plan_level(draft),
        "shape_group": questions_mod.SHAPE if draft.layout_shape_asked else None,
        "lost_windows": lost,
        "gaps": checklist_mod.check(draft),
        "space_choices": script.SPACE_CHOICES,
        "opening_choices": script.OPENING_CHOICES,
        "wall_choices": script.WALL_CHOICES,
    }
    return context, changed
