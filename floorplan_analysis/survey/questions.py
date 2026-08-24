"""What a space still needs answered, and what an answer does to the draft.

Two frontends drive the survey and they disagree about order on purpose. The
terminal walks a fixed route — in at the front door, room by room — because that
is how a person carrying a phone actually moves. The canvas lets the visitor tap
whichever room they are standing in, and asks that room's outstanding questions.

What must not differ is the *content*: which questions a bedroom owes, what
counts as answered, and what an answer changes. That lives here, once. Both
drivers ask this module what is outstanding and hand it back a dict of values;
neither knows how the other orders things, and neither can quietly grow a
question the other does not have.

The state is the draft and nothing else. There is no "pending answer" held
anywhere between requests: whether a size question has been half-answered is
derivable from `provenance` being set while the numbers are still missing, which
is why the canvas can be stateless and a reloaded page cannot lose a step.
"""

from __future__ import annotations

from dataclasses import dataclass, field as dataclass_field
from typing import Any, Callable

from .. import fa
from . import measure, script
from .model import (
    LayoutNotch,
    SurveyConnection,
    SurveyDraft,
    SurveySpace,
    WindowGroup,
)
from .script import Choice


@dataclass(frozen=True, slots=True)
class Field:
    """One input. A canvas renders these together; the terminal asks them in turn."""

    name: str
    kind: str  # choose | choose_many | confirm | number | text
    text: str
    choices: tuple[Choice, ...] = ()
    minimum: float | None = None
    maximum: float | None = None
    default: bool | None = None
    skippable: bool = True
    # Only shown when this other field already holds one of these values. The
    # terminal uses it to skip a prompt; the canvas uses it to grey a row.
    depends_on: tuple[str, tuple[str, ...]] | None = None


@dataclass(frozen=True, slots=True)
class Group:
    """A question and its effect, as one unit."""

    id: str
    title: str
    fields: tuple[Field, ...]
    apply: Callable[[SurveyDraft, str | None, dict[str, Any]], None]
    # Shown once the group is answered, so a reader of the canvas can see what
    # the room already says without opening it.
    summary: Callable[[SurveyDraft, str | None], str | None] | None = None


def _space(draft: SurveyDraft, space_id: str | None) -> SurveySpace | None:
    return draft.by_id(space_id) if space_id else None


def _name(draft: SurveyDraft, space_id: str | None) -> str:
    space = _space(draft, space_id)
    return fa.space_name(space.label, space.type) if space else ""


# --- plan-level --------------------------------------------------------------


def _apply_property(draft: SurveyDraft, _: str | None, values: dict) -> None:
    if values.get("property_type"):
        draft.property_type = values["property_type"]
    if values.get("level"):
        draft.level = values["level"]


def _apply_listing(draft: SurveyDraft, _: str | None, values: dict) -> None:
    area = values.get("listing_area_sqm")
    if area is not None:
        draft.listing_area_sqm = round(float(area), 1)


def _apply_north(draft: SurveyDraft, _: str | None, values: dict) -> None:
    draft.north_known = bool(values.get("north_known"))


def _apply_master(draft: SurveyDraft, _: str | None, values: dict) -> None:
    chosen = values.get("master")
    for space in draft.of_type("bedroom"):
        space.is_master = space.id == chosen


PROPERTY = Group(
    "property", "ملک",
    (
        Field("property_type", "choose", script.Q_PROPERTY, script.PROPERTY_CHOICES),
        Field("level", "choose", script.Q_LEVEL, script.LEVEL_CHOICES,
              depends_on=("property_type", ("villa",))),
    ),
    _apply_property,
)

LISTING = Group(
    "listing", "متراژ آگهی",
    (Field("listing_area_sqm", "number", script.Q_LISTING_AREA, minimum=10, maximum=2000),),
    _apply_listing,
)

NORTH = Group(
    "north", "جهت شمال",
    (Field("north_known", "confirm", script.Q_NORTH, default=True),),
    _apply_north,
)


def _apply_shape(draft: SurveyDraft, _: str | None, values: dict) -> None:
    """Record the outline. Asked once, and skipping it counts as answering it.

    The flag matters as much as the notches: an empty `layout_notches` is both
    "they said it is a rectangle" and "nobody has been asked", and without
    somewhere to put the difference the canvas would keep offering a question
    the visitor has already declined.
    """
    draft.layout_shape_asked = True
    shape = values.get("shape")
    wanted = {"one_notch": 1, "two_notches": 2}.get(shape or "", 0)
    size = values.get("notch_size") or "medium"

    corners: list[str] = []
    for key in ("corner", "corner_2")[:wanted]:
        corner = values.get(key)
        if corner and corner not in corners:
            corners.append(corner)
    draft.layout_notches = [
        LayoutNotch(corner=corner, size=size) for corner in corners
    ]
    # A shape with no corner named is a shape nobody can draw, so it falls back
    # to the rectangle rather than to an arbitrary corner.
    draft.layout_order = []


SHAPE = Group(
    "shape", "شکل خانه",
    (
        Field("shape", "choose", script.Q_SHAPE, script.SHAPE_CHOICES),
        Field("corner", "choose", script.Q_NOTCH_CORNER, script.CORNER_CHOICES,
              depends_on=("shape", ("one_notch", "two_notches"))),
        Field("corner_2", "choose", script.Q_NOTCH_CORNER_2, script.CORNER_CHOICES,
              depends_on=("shape", ("two_notches",))),
        Field("notch_size", "choose", script.Q_NOTCH_SIZE, script.NOTCH_SIZE_CHOICES,
              depends_on=("shape", ("one_notch", "two_notches"))),
    ),
    _apply_shape,
)

# Below this the outline is guesswork: with one or two rooms there is no plan to
# be L-shaped, and a notch would only carve up a drawing nobody can read yet.
SHAPE_FROM_SPACES = 3


def master_group(draft: SurveyDraft) -> Group:
    """Which bedroom is the master — the one answer that is never skippable."""
    return Group(
        "master", "اتاق خواب اصلی",
        (
            Field(
                "master", "choose", script.Q_WHICH_MASTER,
                tuple(
                    Choice(b.id, fa.space_name(b.label, b.type))
                    for b in draft.of_type("bedroom")
                ),
                skippable=False,
            ),
        ),
        _apply_master,
    )


# --- per-space ---------------------------------------------------------------


def _apply_size_method(draft: SurveyDraft, space_id: str | None, values: dict) -> None:
    """Records only the method. The numbers are a separate group.

    Split deliberately: `provenance` doubles as the record of which follow-up is
    owed, so a half-answered size survives a page reload with nothing held in
    memory.
    """
    space = _space(draft, space_id)
    method = values.get("method")
    if space is None or method in (None, "skip"):
        return
    space.provenance = method


def _apply_measured(draft: SurveyDraft, space_id: str | None, values: dict) -> None:
    space = _space(draft, space_id)
    width, length = values.get("width"), values.get("length")
    if space is None or width is None or length is None:
        return
    space.width_m, space.length_m = round(float(width), 2), round(float(length), 2)


def _apply_paced(draft: SurveyDraft, space_id: str | None, values: dict) -> None:
    space = _space(draft, space_id)
    width, length = values.get("width"), values.get("length")
    if space is None or width is None or length is None or not draft.step_length_m:
        return
    space.width_m = measure.paces_to_m(float(width), draft.step_length_m)
    space.length_m = measure.paces_to_m(float(length), draft.step_length_m)


def _apply_area(draft: SurveyDraft, space_id: str | None, values: dict) -> None:
    space = _space(draft, space_id)
    area = values.get("area")
    if space is None or area is None:
        return
    space.area_sqm = round(float(area), 1)
    # An area typed over an apportioned proposal is the visitor's own estimate,
    # and must not keep claiming to have come from the listing.
    if space.provenance == "apportioned":
        space.provenance = "estimated"


def _apply_apportioned(draft: SurveyDraft, space_id: str | None, values: dict) -> None:
    space = _space(draft, space_id)
    if space is None:
        return
    if values.get("accept"):
        suggestion = apportioned_suggestion(draft, space)
        if suggestion is not None:
            space.area_sqm = suggestion
        return
    corrected = values.get("area")
    if corrected is not None:
        space.area_sqm = round(float(corrected), 1)
        space.provenance = "estimated"


def _apply_stride(draft: SurveyDraft, _: str | None, values: dict) -> None:
    height = values.get("height_cm")
    if height is None:
        return
    try:
        draft.step_length_m = measure.stride_from_height(float(height))
    except measure.CalibrationError:
        draft.step_length_m = None


def _apply_windows(draft: SurveyDraft, space_id: str | None, values: dict) -> None:
    """Walls and counts in one go.

    Asked as a single group rather than a wall at a time because "no windows"
    and "windows, walls not yet named" would otherwise be the same empty list —
    and `envelope_checked` has to mean the visitor actually looked.
    """
    space = _space(draft, space_id)
    if space is None:
        return
    has = values.get("has_window")
    if has is None:
        return
    space.envelope_checked = True
    space.windows = []
    if has:
        for wall in values.get("walls") or []:
            count = values.get(f"count_{wall}")
            space.windows.append(
                WindowGroup(wall=wall, count=max(1, int(count or 1)))
            )
    space.exterior_walls = sorted({w.wall for w in space.windows})


def _apply_fixture(draft: SurveyDraft, space_id: str | None, values: dict) -> None:
    space = _space(draft, space_id)
    if space is None:
        return
    fixture = "island" if space.type == "kitchen" else "wardrobe"
    space.fixtures = [f for f in space.fixtures if f != fixture]
    if values.get("has_fixture"):
        space.fixtures.append(fixture)


def apportioned_suggestion(draft: SurveyDraft, space: SurveySpace) -> float | None:
    if draft.listing_area_sqm is None:
        return None
    proposal = measure.apportion(
        draft.listing_area_sqm, [s.type for s in draft.spaces]
    )
    return proposal.get(str(draft.spaces.index(space)))


# --- what is outstanding -----------------------------------------------------


def _size_groups(draft: SurveyDraft, space: SurveySpace) -> list[Group]:
    name = fa.space_name(space.label, space.type)

    if space.provenance == "unknown" and not space.has_size:
        return [
            Group(
                "size_method", "اندازه",
                (Field("method", "choose",
                       script.Q_MEASURE_HOW.format(space=name),
                       script.MEASURE_CHOICES),),
                _apply_size_method,
            )
        ]

    if space.has_size:
        return []

    if space.provenance == "paced":
        if not draft.step_length_m:
            return [
                Group(
                    "stride", "طول قدم",
                    (Field("height_cm", "number", script.Q_HEIGHT,
                           minimum=100, maximum=230),),
                    _apply_stride,
                )
            ]
        return [
            Group(
                "size_paced", "اندازه با قدم",
                (
                    Field("width", "number", script.Q_PACES_WIDTH.format(space=name),
                          minimum=1, maximum=100),
                    Field("length", "number", script.Q_PACES_LENGTH.format(space=name),
                          minimum=1, maximum=100),
                ),
                _apply_paced,
            )
        ]

    if space.provenance == "measured":
        return [
            Group(
                "size_measured", "اندازه با متر",
                (
                    Field("width", "number", script.Q_METRES_WIDTH.format(space=name),
                          minimum=0.3, maximum=60),
                    Field("length", "number", script.Q_METRES_LENGTH.format(space=name),
                          minimum=0.3, maximum=60),
                ),
                _apply_measured,
            )
        ]

    if space.provenance == "estimated":
        return [
            Group(
                "size_area", "مساحت تقریبی",
                (Field("area", "number", script.Q_AREA.format(space=name),
                       minimum=0.5, maximum=500),),
                _apply_area,
            )
        ]

    if space.provenance == "apportioned":
        suggestion = apportioned_suggestion(draft, space)
        if suggestion is None:
            return []
        return [
            Group(
                "size_apportioned", "پیشنهاد از متراژ آگهی",
                (
                    Field("accept", "confirm",
                          script.Q_APPORTION_CONFIRM.format(
                              space=name, area=fa.num(suggestion)),
                          default=True),
                    Field("area", "number", script.Q_AREA.format(space=name),
                          minimum=0.5, maximum=500,
                          depends_on=("accept", ("no",))),
                ),
                _apply_apportioned,
            )
        ]

    return []


def _window_group(space: SurveySpace) -> Group:
    name = fa.space_name(space.label, space.type)
    fields: list[Field] = [
        Field("has_window", "confirm", script.Q_HAS_WINDOW.format(space=name)),
        Field("walls", "choose_many", script.Q_WINDOW_WALL, script.WALL_CHOICES,
              depends_on=("has_window", ("yes",))),
    ]
    fields += [
        Field(f"count_{wall.value}", "number",
              script.Q_WINDOW_COUNT.format(wall=fa.WALL[wall.value]),
              minimum=1, maximum=20, depends_on=("walls", (wall.value,)))
        for wall in script.WALL_CHOICES
    ]
    return Group("windows", "بازشوها", tuple(fields), _apply_windows)


def _fixture_group(space: SurveySpace) -> Group | None:
    if space.type == "kitchen":
        return Group(
            "fixture", "جزیره",
            (Field("has_fixture", "confirm", script.Q_ISLAND, default=False),),
            _apply_fixture,
        )
    if space.type in {"bedroom", "closet"}:
        name = fa.space_name(space.label, space.type)
        return Group(
            "fixture", "کمد دیواری",
            (Field("has_fixture", "confirm",
                   script.Q_WARDROBE.format(space=name), default=False),),
            _apply_fixture,
        )
    return None


def outstanding(draft: SurveyDraft, space_id: str) -> list[Group]:
    """Everything this space still owes, most useful first."""
    space = _space(draft, space_id)
    if space is None:
        return []

    groups = list(_size_groups(draft, space))
    if not space.envelope_checked:
        groups.append(_window_group(space))
    fixture = _fixture_group(space)
    if fixture is not None and not space.fixtures:
        groups.append(fixture)
    return groups


def answered(draft: SurveyDraft, space_id: str) -> list[Group]:
    """Groups already dealt with, so a canvas can offer them for re-answering."""
    space = _space(draft, space_id)
    if space is None:
        return []
    done: list[Group] = []
    if space.has_size:
        done.append(
            Group("size_area", "اندازه",
                  (Field("area", "number",
                         script.Q_AREA.format(space=fa.space_name(space.label, space.type)),
                         minimum=0.5, maximum=500),),
                  _apply_area)
        )
    if space.envelope_checked:
        done.append(_window_group(space))
    return done


def settle(draft: SurveyDraft) -> None:
    """Fill in what the draft already implies, so it is never asked.

    Kept apart from `plan_level` on purpose: a function that reports which
    questions are outstanding must not also be the thing that answers one of
    them, or the answer depends on whether anybody happened to ask.
    """
    bedrooms = draft.of_type("bedroom")
    if len(bedrooms) == 1 and not bedrooms[0].is_master:
        bedrooms[0].is_master = True


def plan_level(draft: SurveyDraft) -> list[Group]:
    """Questions about the property rather than about any one room. Pure."""
    if not draft.spaces:
        return [PROPERTY, LISTING, NORTH]

    groups: list[Group] = []
    bedrooms = draft.of_type("bedroom")
    if len(bedrooms) > 1 and not any(b.is_master for b in bedrooms):
        groups.append(master_group(draft))
    if len(draft.spaces) >= SHAPE_FROM_SPACES and not draft.layout_shape_asked:
        groups.append(SHAPE)
    return groups


# --- doors -------------------------------------------------------------------


def door_groups(draft: SurveyDraft, space_id: str | None) -> list[Group]:
    """Which way each of this room's doors swings.

    Never outstanding. Somebody meeting a flat for the first time should not be
    stopped at every doorway to think about hinges, so this sits under the
    corrections and is only found by someone who went looking. It moves the
    quarter-circle on the drawing and nothing else.
    """
    space = _space(draft, space_id)
    if space is None:
        return []

    groups: list[Group] = []
    for index, connection in enumerate(draft.connections):
        if space.id not in (connection.from_id, connection.to_id):
            continue
        if connection.kind in ("open_boundary", "cased_opening"):
            # No leaf, nothing to swing.
            continue
        a, b = connection.from_id, connection.to_id
        groups.append(
            Group(
                f"swing_{index}", "جهت باز شدن در",
                (
                    Field(
                        "swing_into", "choose",
                        script.Q_DOOR_SWING.format(a=_name(draft, a), b=_name(draft, b)),
                        (
                            Choice(a, f"به داخل {_name(draft, a)}"),
                            Choice(b, f"به داخل {_name(draft, b)}"),
                        ),
                    ),
                ),
                _swing_setter(index),
            )
        )
    return groups


def _swing_setter(index: int) -> Callable[[SurveyDraft, str | None, dict], None]:
    def apply(draft: SurveyDraft, _: str | None, values: dict) -> None:
        if index < len(draft.connections):
            target = values.get("swing_into")
            connection = draft.connections[index]
            if target in (connection.from_id, connection.to_id):
                connection.swing_into = target
    return apply


# --- adding a space ----------------------------------------------------------


def add_space(
    draft: SurveyDraft, space_type: str, *, from_id: str | None = None,
    opening: str | None = None, label: str | None = None,
) -> SurveySpace:
    """A new room, optionally joined to one already recorded."""
    space = SurveySpace(id=draft.next_space_id(), type=script.space_type_of(space_type))
    if label:
        space.label = label
    draft.spaces.append(space)
    if from_id and opening and draft.by_id(from_id):
        draft.connections.append(
            SurveyConnection(from_id=from_id, to_id=space.id, kind=opening)
        )
    return space


def needs_label(draft: SurveyDraft, space_type: str) -> bool:
    """Only worth asking once two rooms would share a name."""
    return bool(draft.of_type(script.space_type_of(space_type)))


# --- the terminal's adapter --------------------------------------------------


def collect(ui, group: Group, draft: SurveyDraft, space_id: str | None) -> dict[str, Any]:
    """Ask a group's fields one at a time, the way a terminal has to.

    Lives here beside the group definitions rather than in `session.py`, so a
    field added to a group cannot be forgotten on the way to the prompt.
    """
    values: dict[str, Any] = {}
    for item in group.fields:
        if item.depends_on is not None:
            other, wanted = item.depends_on
            got = values.get(other)
            if isinstance(got, list):
                if not set(wanted) & set(got):
                    continue
            elif got is True:
                if "yes" not in wanted:
                    continue
            elif got is False:
                if "no" not in wanted:
                    continue
            elif got not in wanted:
                continue

        if item.kind == "choose":
            values[item.name] = ui.choose(item.text, item.choices)
        elif item.kind == "choose_many":
            values[item.name] = ui.choose_many(item.text, item.choices)
        elif item.kind == "confirm":
            values[item.name] = ui.confirm(item.text, default=item.default)
        elif item.kind == "number":
            values[item.name] = ui.number(
                item.text, minimum=item.minimum or 0.0,
                maximum=item.maximum, skip=item.skippable,
            )
        else:
            values[item.name] = ui.text(item.text, skip=item.skippable)
    return values


def ask(ui, group: Group, draft: SurveyDraft, space_id: str | None) -> None:
    group.apply(draft, space_id, collect(ui, group, draft, space_id))
