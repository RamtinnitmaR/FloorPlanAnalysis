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
from .photoplan import assemble

# Rooms a buyer asks to see. A missing storeroom is worth a mention at most.
_WANTED = {"reception", "living", "kitchen", "bedroom", "bathroom", "dining"}


def _measured(tour: Tour, names: dict[str, str]) -> list[Gap]:
    """What stands between these photographs and a floor plan."""
    gaps: list[Gap] = []
    nameless = [s for s in tour.scenes if not s.label]
    if nameless:
        gaps.append(Gap(
            "warning",
            f"{fa.num(len(nameless))} عکس اسم ندارد. خریدار به‌جای نام اتاق «نقطه‌ی ۱» می‌بیند.",
            nameless[0].id,
        ))
    # One line for the lot: a tour that was just uploaded is not nine problems.
    rough = [s for s in tour.scenes if s.measurable and not s.outline]
    if rough:
        gaps.append(Gap(
            "warning",
            (f"شکل «{names[rough[0].id]}» تأیید نشده، پس روی نقشه نیست." if len(rough) == 1
             else f"شکل {fa.num(len(rough))} اتاق تأیید نشده، پس روی نقشه نیستند."),
            rough[0].id,
        ))
    doorless = [s for s in tour.scenes if not s.passages and not arrows(tour, s)]
    if doorless and len(tour.scenes) > 1:
        gaps.append(Gap(
            "warning",
            (f"درهای «{names[doorless[0].id]}» علامت نخورده؛ از آن راهی به بیرون نیست."
             if len(doorless) == 1 else
             f"درهای {fa.num(len(doorless))} عکس علامت نخورده؛ از آن‌ها راهی به بیرون نیست."),
            doorless[0].id,
        ))
    said = set()
    for problem in assemble(tour).problems:
        here, other = names.get(problem.scene), names.get(problem.other)
        text = {
            "one_sided": f"در «{here}» هم بگویید کدام در به «{other}» می‌رود؛ دو اتاق از روی "
                         "همین کنار هم چیده می‌شوند.",
            "which_way": f"معلوم نیست «{here}» رو به کدام طرف است. یک در یا پنجره که در "
                         f"«{other}» هم علامت زده‌اید، اینجا هم علامت بزنید.",
            "overlap": f"«{here}» و «{other}» روی نقشه روی هم افتاده‌اند. شکل یکی یا جای "
                       "یک در اشتباه است.",
            "crooked": f"درِ بین «{here}» و «{other}» در دو عکس با هم نمی‌خواند؛ جایش را "
                       "دوباره علامت بزنید.",
        }[problem.kind]
        if text not in said:
            said.add(text)
            gaps.append(Gap("warning", text, problem.scene))
    adrift = [
        s for s in tour.scenes
        if s.outline and s.x is None and any(o.outline and o.x is not None for o in tour.scenes)
        and not any(g.space_id == s.id for g in gaps)
    ]
    for scene in adrift:
        gaps.append(Gap(
            "warning",
            f"«{names[scene.id]}» به بقیه‌ی خانه وصل نیست. درهایش را علامت بزنید.", scene.id,
        ))
    if any(not s.measurable for s in tour.scenes):
        gaps.append(Gap(
            "info",
            "از پانورامای گوشی نقشه درنمی‌آید، چون کف اتاق در آن پیدا نیست. برای نقشه "
            "دوربین ۳۶۰ یا اپی لازم است که با گوشی عکس کره‌ای کامل بگیرد.",
        ))
    return gaps


def check(tour: Tour) -> list[Gap]:
    """Worst first. `space_id` carries the *scene* to go to, where there is one."""
    if not tour.scenes:
        return [Gap("blocker", "هنوز عکسی اضافه نشده؛ تور چیزی برای نشان دادن ندارد.")]

    names = tour.names()
    gaps: list[Gap] = []

    if tour.measured:
        gaps += _measured(tour, names)
    elif tour.plan:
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
    # Before its doors are marked a photograph is unreachable as a matter of
    # course, and `_measured` has already said so once.
    lost = [s for s in unreachable(tour) if not tour.measured or s.passages]
    for scene in lost:
        gaps.append(Gap(
            "warning",
            f"با فلش‌ها نمی‌شود به «{names[scene.id]}» رسید؛ خریدار فقط از نوار "
            "پایین پیدایش می‌کند.",
            scene.id,
        ))
    if len(tour.scenes) > 1 and not tour.measured:
        for scene in tour.scenes:
            stuck = scene.id in aligned or position(tour, scene) is None
            if stuck and not arrows(tour, scene):
                gaps.append(Gap(
                    "warning",
                    f"از «{names[scene.id]}» راهی به بیرون نیست؛ هیچ فلشی ندارد.",
                    scene.id,
                ))

    if tour.plan and not tour.measured:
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
