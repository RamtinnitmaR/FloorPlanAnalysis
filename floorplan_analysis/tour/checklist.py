"""What is still missing from a tour, stated as what the buyer will run into.

The same idea as `survey/checklist.py`, and for the same reason: the agent is
still standing in the flat, and "scene p4 has no heading" does not tell anybody
to do anything.
"""

from __future__ import annotations

from .. import fa
from ..survey.checklist import Gap
from .geometry import arrows, position, unreachable
from .model import Tour

# Rooms a buyer asks to see. A missing storeroom is worth a mention at most.
_WANTED = {"reception", "living", "kitchen", "bedroom", "bathroom", "dining"}


def check(tour: Tour) -> list[Gap]:
    """Worst first. `space_id` carries the *scene* to go to, where there is one."""
    if not tour.scenes:
        return [Gap("blocker", "هنوز عکسی اضافه نشده؛ تور چیزی برای نشان دادن ندارد.")]

    names = tour.names()
    gaps: list[Gap] = []

    if tour.plan:
        for scene in tour.scenes:
            if tour.plan.room(scene.room_id) is None:
                gaps.append(Gap(
                    "warning",
                    f"نگفته‌اید «{names[scene.id]}» عکس کدام اتاق است؛ روی نقشه "
                    "دیده نمی‌شود.",
                    scene.id,
                ))
            elif scene.heading is None and len(tour.scenes) > 1:
                gaps.append(Gap(
                    "warning",
                    f"جهت عکس «{names[scene.id]}» مشخص نیست، پس فلشِ رفتن به "
                    "اتاق‌های دیگر در آن ساخته نشده.",
                    scene.id,
                ))

    aligned = {s.id for s in tour.scenes if s.heading is not None}
    lost = unreachable(tour)
    for scene in lost:
        gaps.append(Gap(
            "warning",
            f"با فلش‌ها نمی‌شود به «{names[scene.id]}» رسید؛ خریدار فقط از نوار "
            "پایین پیدایش می‌کند.",
            scene.id,
        ))
    if len(tour.scenes) > 1:
        for scene in tour.scenes:
            stuck = scene.id in aligned or not tour.plan or position(tour, scene) is None
            if stuck and not arrows(tour, scene):
                gaps.append(Gap(
                    "warning",
                    f"از «{names[scene.id]}» راهی به بیرون نیست؛ هیچ فلشی ندارد.",
                    scene.id,
                ))

    if tour.plan:
        taken = {s.room_id for s in tour.scenes}
        for room in tour.plan.rooms:
            if room.id not in taken:
                wanted = room.type in _WANTED
                gaps.append(Gap(
                    "warning" if wanted else "info",
                    f"از «{room.name}» عکسی نیست."
                    + (" خریدار معمولاً سراغش را می‌گیرد." if wanted else ""),
                ))

    # One line however many there are: it is one camera setting to change.
    soft = [s for s in tour.scenes if s.sizes[-1] < 4000]
    if soft:
        gaps.append(Gap(
            "info",
            f"عکس {fa.join([f'«{names[s.id]}»' for s in soft])} کم‌وضوح است و در "
            "تمام‌صفحه کمی مات دیده می‌شود. اگر دوربین تنظیم کیفیت دارد، روی "
            "بالاترین بگذارید.",
        ))

    order = {"blocker": 0, "warning": 1, "info": 2}
    return sorted(gaps, key=lambda g: order[g.severity])
