"""پلان ایرانی: برچسب فارسی، عدد فارسی، و قاعده‌هایی که فقط اینجا معنا دارند.

Everything in this file is a claim about the Iranian path specifically: that a
Persian dimension string parses to the same millimetres a Latin one would, that
«هال» and «پذیرایی» do not collapse into one type, that a سرویس بهداشتی counts as
half a bathroom rather than a whole one, and that the guest-route rules fire.
"""

from __future__ import annotations

import pytest

from floorplan_analysis import derive, fa
from floorplan_analysis.normalize import parse_dimension, parse_dimension_verbose
from floorplan_analysis.scoring.categories import score_all
from floorplan_analysis.scoring.household import evaluate
from floorplan_analysis.scoring.overall import overall
from floorplan_analysis.schemas import Profile
from floorplan_analysis.validate import check_null_findings, check_numbers, check_unverifiable

from .fixtures.synthetic_plan import iranian_plan


@pytest.fixture
def ctx():
    return derive.build(*iranian_plan())


# --- ابعاد فارسی -------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "width_mm", "length_mm"),
    [
        ("۳٫۵۰ در ۴٫۲۰ متر", 3500, 4200),   # متر، با «در»
        ("۳٫۵۰ × ۴٫۲۰", 3500, 4200),        # متر، بدون واحد
        ("۳۵۰ × ۴۲۰", 3500, 4200),          # سانتی‌متر، بدون واحد
        ("۳۵۰ در ۴۲۰ سانتی‌متر", 3500, 4200),  # با نیم‌فاصله در واحد
        ("۳۵۰۰ در ۴۲۰۰ میلی‌متر", 3500, 4200),
        ("۲٫۵*۳", 2500, 3000),              # ستاره به‌جای ضرب‌در
        ("حدود ۳ در ۴ متر", 3000, 4000),    # «حدوداً» بخشی از ابعاد نیست
        ("٣٫٥٠ × ٤٫٢٠", 3500, 4200),        # ارقام عربی
    ],
)
def test_persian_dimension_formats(text, width_mm, length_mm):
    result = parse_dimension(text)
    assert (result.width_mm, result.length_mm) == (width_mm, length_mm)
    assert result.source == "printed"


def test_a_bare_decimal_pair_reads_as_metres_not_millimetres():
    """«۴٫۲۰ × ۳٫۵۰» یعنی متر. خواندنش به‌عنوان میلی‌متر اتاق را ۴ میلی‌متری می‌کند."""
    assert parse_dimension("۴٫۲۰ × ۳٫۵۰").area_sqm == 14.7


def test_one_decimal_component_fixes_the_unit_for_the_other():
    """در «۲٫۵ × ۳»، عدد صحیح هم متر است، نه سانتی‌متر."""
    assert parse_dimension("۲٫۵ × ۳").length_mm == 3000


def test_printed_area_is_kept_as_an_area_not_read_as_a_width():
    """پلان ایرانی اغلب به‌جای دو ضلع، متراژ اتاق را می‌نویسد."""
    result = parse_dimension("۱۸ متر مربع")
    assert result.area_sqm == 18.0
    assert result.width_mm is None
    assert result.source == "printed"


def test_a_failure_reason_is_written_in_persian():
    _, reason = parse_dimension_verbose("نامفهوم")
    assert reason is not None
    assert "شناخته نشد" in reason


# --- واژگان ------------------------------------------------------------------


def test_hall_and_reception_do_not_collapse_into_one_type(ctx):
    """«هال» نشیمن است و «پذیرایی» فضای مهمان؛ یکی شمردن‌شان یک فضا را گم می‌کند."""
    by_id = {s.id: s for s in ctx.derived.spaces}
    assert by_id["s09"].type == "living"       # هال
    assert by_id["s08"].type == "reception"    # پذیرایی
    assert by_id["s11"].type == "hall"         # راهرو
    assert ctx.derived.reception_ids == ["s08"]


def test_toilet_is_not_counted_as_a_bathroom(ctx):
    assert ctx.derived.bathroom_ids == ["s04"]
    assert ctx.derived.toilet_ids == ["s05"]


def test_a_separate_toilet_counts_as_half_a_bathroom(ctx):
    """یک حمام و یک سرویس مجزا برای سه خواب: ۱٫۵ سرویس، نه ۲ تا و نه ۱ تا."""
    signals = {
        s.name: s for c in score_all(ctx) for s in c.signals
    }
    assert signals["bathrooms_per_bedroom"].value == pytest.approx(0.5)


def test_a_persian_master_label_is_recognised(ctx):
    assert ctx.derived.master_id == "s01"


def test_storage_counts_towards_the_storage_ratio(ctx):
    """انباری هم مثل کمد جای نگهداری است و باید در سرانه‌ی انباری بیاید."""
    # یک انباری، یک کمد دیواری، و یک wardrobe توکار برای سه اتاق خواب.
    assert ctx.derived.storage_per_bedroom == pytest.approx(1.0)


# --- قاعده‌های ایرانی ---------------------------------------------------------


def _signal(ctx, name):
    for category in score_all(ctx):
        for signal in category.signals:
            if signal.name == name:
                return signal
    raise AssertionError(f"سیگنال {name} پیدا نشد")


def test_guest_route_avoiding_private_space_is_rewarded(ctx):
    signal = _signal(ctx, "guest_route_privacy")
    assert signal.resolved
    assert signal.delta > 0


def test_guest_route_through_a_bedroom_is_penalised():
    """اگر مهمان مجبور باشد از اتاق خواب رد شود، همان قاعده باید منفی بدهد."""
    pass_a, pass_b, pass_c = iranian_plan()
    # ورودی را از پذیرایی جدا می‌کنیم و تنها مسیر باقی‌مانده از اتاق خواب می‌گذرد.
    pass_b.openings = [o for o in pass_b.openings if not (o.from_ == "s10" and o.to == "s08")]
    pass_b.openings.append(
        type(pass_b.openings[0])(**{"from": "s10", "to": "s02", "kind": "swing_door",
                                    "confidence": 0.9})
    )
    pass_b.openings.append(
        type(pass_b.openings[0])(**{"from": "s02", "to": "s08", "kind": "swing_door",
                                    "confidence": 0.9})
    )
    signal = _signal(derive.build(pass_a, pass_b, pass_c), "guest_route_privacy")
    assert signal.resolved
    assert signal.delta < 0


def test_kitchen_that_can_serve_the_reception_is_rewarded(ctx):
    signal = _signal(ctx, "kitchen_serves_reception")
    assert signal.resolved
    assert signal.delta > 0


def test_south_facing_openings_are_scored(ctx):
    signal = _signal(ctx, "south_facing_ratio")
    assert signal.resolved
    # پذیرایی، دو خواب و ناهارخوری/آشپزخانه: بیش از نیمی رو به جنوب نیستند،
    # ولی صفر هم نیست.
    assert signal.delta == 0.0
    assert 0.0 < signal.value < 0.5


def test_a_plan_with_no_southern_opening_is_penalised():
    pass_a, pass_b, pass_c = iranian_plan()
    for space in pass_c.spaces:
        for opening in space.openings_to_outside:
            if opening.wall == "south":
                opening.wall = "north"
    signal = _signal(derive.build(pass_a, pass_b, pass_c), "south_facing_ratio")
    assert signal.delta < 0


def test_separate_reception_and_living_reads_as_adaptability(ctx):
    signal = _signal(ctx, "reception_and_living_separate")
    assert signal.value is True
    assert signal.delta > 0


# --- مهمان‌داری ---------------------------------------------------------------


def test_guest_hosting_sub_score_appears_only_for_a_hosting_household(ctx):
    categories = score_all(ctx)
    general = overall(categories).score

    quiet = evaluate(ctx, categories, Profile(hosts_guests="rarely"), general)
    assert not any(s.name == "guest_hosting" for s in quiet.sub_scores)

    hosting = evaluate(ctx, categories, Profile(hosts_guests="often"), general)
    guest = next(s for s in hosting.sub_scores if s.name == "guest_hosting")
    # این پلان پذیرایی مستقل، سرویس در دسترس و آشپزخانه‌ی نزدیک دارد.
    assert guest.score >= 80
    assert guest.concerns == []


def test_guest_hosting_flags_a_plan_with_no_reception():
    """خانه‌ای که فقط نشیمن دارد، مهمان را وسط زندگی خانواده می‌نشاند."""
    pass_a, pass_b, pass_c = iranian_plan()
    pass_a.spaces[7].type = "living"   # پذیرایی → نشیمن دوم
    ctx = derive.build(pass_a, pass_b, pass_c)
    categories = score_all(ctx)
    fit = evaluate(ctx, categories, Profile(hosts_guests="often"), overall(categories).score)
    guest = next(s for s in fit.sub_scores if s.name == "guest_hosting")
    assert any("پذیرایی مستقل" in c for c in guest.concerns)


# --- گزارش و اعتبارسنجی -------------------------------------------------------


def test_the_report_speaks_persian():
    """یافته‌های «نبودِ داده» باید فارسی باشند، نه ترجمه‌نشده رد شوند."""
    from floorplan_analysis import report as report_mod

    pass_a, pass_b, pass_c = iranian_plan()
    pass_a.plan.north_arrow_present = False
    pass_a.plan.stated_total_area.text = None
    pass_a.spaces[2].dimension_text = None
    ctx = derive.build(pass_a, pass_b, pass_c)

    findings = report_mod.collect_null_findings(ctx, score_all(ctx), [])
    assert len(findings) >= 3
    assert all(any("؀" <= ch <= "ۿ" for ch in f) for f in findings)
    assert any("فلش شمال" in f for f in findings)


def test_persian_digits_in_the_narrative_are_checked_not_waved_through():
    """«۹۹٫۹» همان ادعای 99.9 است و باید مثل آن رد شود."""
    payload = {"scores": {"overall": {"score": 78.5}}}
    kept, rejected, _ = check_numbers(
        "پلان امتیاز ۷۸٫۵ گرفته است. پارکینگ ۹۹٫۹ مترمربع است.", payload
    )
    assert len(rejected) == 1
    assert "99.9" in rejected[0]["numbers"]
    assert "۷۸٫۵" in kept


def test_an_unverifiable_persian_assertion_is_flagged():
    assert check_unverifiable("جنس دیوار عایق صوتی خوبی فراهم می‌کند.")


def test_an_unverifiable_persian_topic_phrased_as_an_action_passes():
    assert check_unverifiable(
        "عایق صوتی دیوارها را با سازنده بررسی کنید، چون از روی نقشه قابل ارزیابی نیست."
    ) == []


def test_a_persian_null_finding_the_narrative_ignored_is_reported():
    findings = [
        "فلش شمال روی نقشه نیست.",
        "متراژ کل روی نقشه چاپ نشده است.",
    ]
    text = "روی نقشه فلش شمال دیده نمی‌شود، پس جهت‌ها فرضی‌اند."
    unaddressed = check_null_findings(text, findings)
    assert len(unaddressed) == 1
    assert "متراژ" in unaddressed[0]


def test_persian_digit_helpers_round_trip():
    assert fa.to_fa_digits("14.89") == "۱۴.۸۹"
    assert fa.to_latin_digits("۱۴٫۸۹") == "14.89"
    assert fa.num(78.5) == "۷۸.۵"
    assert fa.pct(0.83) == "۸۳٪"
