"""A tour: photographs, where each was taken, and which way it was facing.

Three angles recur and mixing them up is the easiest way to break everything
here, so they are named once:

  - **yaw** is measured *in the photograph*: 0 is the middle of the image,
    positive is to the right, in degrees. A hand-placed arrow is stored as a yaw
    because it is pinned to something visible in the picture.
  - **bearing** is measured *on the plan*: 0 is the top of the sheet, clockwise.
  - **heading** joins the two: the bearing the middle of the photograph faces.
    `bearing = heading + yaw`. It is the one number an agent supplies per photo,
    and until it is known nothing on the plan can be drawn into the picture.
"""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from ..schemas import OpeningKind, SpaceType, Strict, Wall


class PlanRoom(Strict):
    id: str
    # Already disambiguated: a flat with two bedrooms has two names here, since
    # "go to اتاق خواب" twice is not a choice anyone can make.
    name: str
    type: SpaceType
    area_sqm: float | None = None
    x0: float
    y0: float
    x1: float
    y1: float
    # The outline, for a room measured from its photograph. A surveyed room is
    # always the rectangle above; for these it is the box around the outline.
    points: list[tuple[float, float]] | None = None


class PlanDoor(Strict):
    a: str
    b: str
    kind: OpeningKind
    x: float
    y: float


class PlanWindow(Strict):
    room: str
    wall: Wall
    x: float
    y: float


class TourPlan(Strict):
    """The floor plan, from one of two places.

    `photos` is measured from the photographs by `photoplan.py` and is redrawn
    whenever one of them changes: it has no other source to disagree with.

    `survey` is the plan as it stood when the tour was made.

    A snapshot rather than a reference to the draft. The solver may rearrange an
    unfrozen draft the next time somebody opens it, and a published tour whose
    arrows move because someone answered a survey question would be a bug nobody
    could ever trace. Refreshing it is a button, and a decision.
    """

    rooms: list[PlanRoom]
    doors: list[PlanDoor]
    windows: list[PlanWindow] = Field(default_factory=list)
    north_known: bool = False
    svg: str
    source: Literal["survey", "photos"] = "survey"

    def room(self, room_id: str | None) -> PlanRoom | None:
        return next((r for r in self.rooms if r.id == room_id), None)


class Link(Strict):
    """An arrow somebody placed by hand. Overrides whatever the plan says."""

    to: str
    yaw: float
    pitch: float


class InfoPoint(Strict):
    """Something worth pointing at: a new boiler, a view, a built-in wardrobe."""

    id: str
    yaw: float
    pitch: float
    title: str
    text: str | None = None


class Passage(Strict):
    """A door seen in the photograph, and the photograph that is behind it.

    One direction is enough. The outline knows how far away the wall is, so the
    agent aims at the middle of a door at any height, once from either side, and
    those two marks are what the rooms are joined by.
    """

    id: str
    to: str
    yaw: float
    kind: OpeningKind = "swing_door"


# The box an ordinary photograph is fitted into, and part of its file's name.
PICTURE_WIDTH = 1600


class Picture(Strict):
    """An ordinary photograph of the listing, kept with the room it shows."""

    id: str
    scene: str
    image: str
    width: int
    height: int


class Scene(Strict):
    """One photograph, from one spot."""

    id: str
    room_id: str | None = None
    # Only used when there is no room to take a name from.
    label: str | None = None

    # Content hash; the files are `<image>-<width>.jpg`. See `images.py`.
    image: str
    sizes: list[int]
    # How much of the sphere the photograph covers. A phone sweep is not a full
    # sphere, and the viewer stops at its edges rather than showing black.
    hfov: float = 360.0
    pitch_min: float = -90.0
    pitch_max: float = 90.0
    # True for a sweep, whose `hfov` is an estimate the agent may correct.
    sweep: bool = False

    # The room's floor as the agent confirmed it, in camera heights around the
    # lens, in the photograph's own frame. See `shape.py`.
    outline: list[tuple[float, float]] | None = None
    # From the lens to the ceiling, in the same unit.
    ceiling: float | None = None
    passages: list[Passage] = Field(default_factory=list)
    # The yaw of each window's middle.
    windows: list[float] = Field(default_factory=list)
    # Another photograph of the same room, which is the one that shapes it.
    same_room: str | None = None

    heading: float | None = None
    # Metres on the plan. None means "the middle of the room", worked out rather
    # than stored so that refreshing the plan moves it too.
    x: float | None = None
    y: float | None = None

    # Tipped slightly down, the way people look at a room, so the arrows on its
    # floor are in view from the start.
    start_yaw: float = 0.0
    start_pitch: float = -6.0

    links: list[Link] = Field(default_factory=list)
    # Scenes the plan would link to, that the agent took out.
    hidden_links: list[str] = Field(default_factory=list)
    info: list[InfoPoint] = Field(default_factory=list)

    @property
    def measurable(self) -> bool:
        """All the way round, and down to where the walls meet the floor.

        A phone's ordinary panorama is neither. A sphere made by a phone app
        often misses the last of the floor under the photographer, and that is
        fine: at 55 degrees down the foot of any wall a metre away is in it. On
        the sample rooms the first guess is as good there as with the lot, and
        clearly worse five degrees short of it.
        """
        return not self.sweep and self.hfov >= 359 and self.pitch_min <= -55


class Tour(Strict):
    # The secret half. On disk, so whoever runs the server can recover a lost
    # link; never in anything `view.py` builds.
    edit_id: str
    title: str = "تور مجازی"
    # Whatever the host application calls this listing. Opaque here.
    property_id: str | None = None
    draft_id: str | None = None
    plan: TourPlan | None = None
    # How high the lens was. The scale of a plan measured from photographs, and
    # the only number in it that nobody can read off the picture.
    camera_height_m: float = 1.5
    pictures: list[Picture] = Field(default_factory=list)
    scenes: list[Scene] = Field(default_factory=list)
    start: str | None = None
    published: bool = False

    def scene(self, scene_id: str | None) -> Scene | None:
        return next((s for s in self.scenes if s.id == scene_id), None)

    def start_scene(self) -> Scene | None:
        return self.scene(self.start) or (self.scenes[0] if self.scenes else None)

    @property
    def measured(self) -> bool:
        """Is its plan made from the photographs, or going to be?"""
        return self.plan is None or self.plan.source == "photos"

    def next_scene_id(self) -> str:
        """Never reused after a deletion: links and `#p3` URLs name these."""
        taken = [int(s.id[1:]) for s in self.scenes if s.id[1:].isdigit()]
        linked = [
            int(link.to[1:]) for s in self.scenes for link in s.links
            if link.to[1:].isdigit()
        ]
        return f"p{max(taken + linked, default=0) + 1}"

    def names(self) -> dict[str, str]:
        """What to call each scene. Two in one room are told apart by number."""
        from .. import fa

        by_room: dict[str, list[Scene]] = {}
        for scene in self.scenes:
            if scene.room_id:
                by_room.setdefault(scene.room_id, []).append(scene)

        out: dict[str, str] = {}
        for index, scene in enumerate(self.scenes, start=1):
            room = self.plan.room(scene.room_id) if self.plan else None
            if room is None:
                out[scene.id] = scene.label or f"نقطه‌ی {fa.num(index)}"
                continue
            siblings = by_room[scene.room_id]
            out[scene.id] = room.name if len(siblings) == 1 else (
                f"{room.name} ({fa.num(siblings.index(scene) + 1)})"
            )
        return out
