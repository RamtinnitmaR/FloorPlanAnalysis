"""Command line entry point: analyze, rescore, parse-dim, eval."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from . import config, fa
from .cache import Cache
from .extract import providers as providers_mod
from .extract.client import ExtractionClient, MissingCredentials
from .extract.passes import PreflightRejection
from .ingest import IngestRejection
from .normalize import parse_dimension_verbose
from .pipeline import analyze, rescore
from .schemas import Profile, Report


def _load_profile(path: str | None) -> Profile | None:
    if not path:
        return None
    return Profile.model_validate(json.loads(Path(path).read_text()))


def _progress(verbose: bool):
    def note(message: str) -> None:
        if verbose:
            print(f"  · {message}", file=sys.stderr)

    return note


def render_text(report: Report) -> str:
    """گزارش متنی فارسی.

    ستون‌بندیِ عرض‌ثابت اینجا عمداً کنار گذاشته شده: عرض نمایشی متن فارسی در
    ترمینال با تعداد کاراکترها یکی نیست، و هر padding‌ای ستون‌ها را کج می‌کند.
    عددها با ارقام فارسی چاپ می‌شوند، اما sha و نام مدل دست‌نخورده می‌مانند تا
    قابل کپی کردن باشند.
    """
    lines: list[str] = []
    out = lines.append

    overall = report.overall
    headline = (
        f"{fa.num(overall.score)} ({overall.band})"
        if overall.score is not None
        else "بدون امتیاز کلی — همه‌ی دسته‌ها به دلیل کمبود داده کنار گذاشته شدند"
    )
    out(f"امتیاز کلی زیست‌پذیری: {headline}")
    out(f"تصویر: ضلع بزرگ {fa.num(report.image.long_edge_px)} پیکسل · sha {report.sha256[:12]}")
    out("")

    out("دسته‌ها")
    for category in report.categories:
        label = fa.CATEGORY.get(category.category, category.category)
        if category.score is None:
            out(f"  {label}: — داده‌ی ناکافی (پوشش {fa.pct(category.coverage)})")
            continue
        cap = f" [سقف‌خورده در {fa.num(category.capped_at)}]" if category.capped_at else ""
        out(f"  {label}: {fa.num(category.score)} (پوشش {fa.pct(category.coverage)}){cap}")
    out("")

    if report.household_fit:
        fit = report.household_fit
        out("تناسب با خانوار")
        if fit.score is not None:
            out(f"  امتیاز وزن‌دار: {fa.num(fit.score)} ({fit.band})")
        if fit.rule_conflict:
            out(f"  ⚠ {fit.rule_conflict}")
        for sub in fit.sub_scores:
            out(f"  {fa.SUBSCORE.get(sub.name, sub.name)}: {fa.num(sub.score)}")
            for finding in sub.findings:
                out(f"      · {finding}")
            for caveat in sub.caveats:
                out(f"      ! {caveat}")
        if fit.priorities:
            out("  اولویت‌ها")
            for item in fit.priorities:
                out(f"    {fa.num(item.rank)}. {item.text}")
        out("")

    if report.null_findings:
        out("آنچه نقشه به ما نمی‌گوید")
        for finding in report.null_findings:
            out(f"  · {finding}")
        out("")

    if report.narrative:
        out("یافته‌ها")
        out(report.narrative)
        out("")

    validation = report.narrative_validation
    if validation and validation.get("rejected_sentences"):
        out("اعتبارسنج")
        for item in validation["rejected_sentences"]:
            numbers = fa.to_fa_digits("، ".join(item["numbers"]))
            out(f"  ✗ حذف شد (عدد بی‌پشتوانه: {numbers}): {item['sentence']}")
        out("")

    meta = report.meta
    if meta.passes:
        out("هزینه و زمان")
        for entry in meta.passes:
            out(
                f"  {entry.name} — {fa.num(entry.latency_s, 2)}s · "
                f"ورودی {fa.num(entry.input_tokens)} · خروجی {fa.num(entry.output_tokens)} · "
                f"تفکر {fa.num(entry.thinking_tokens)} · "
                f"خوانده‌شده از کش {fa.num(entry.cache_read_tokens)} · "
                # Which key served the pass: with a chain, two runs of the same
                # plan can disagree because they landed on different models.
                f"{entry.model}"
            )
        out(f"  مجموع — {fa.num(meta.total_latency_s, 2)}s")
    if meta.dimension_parse_failures:
        out("")
        out("ابعادی که خوانده نشد (نشانه‌ی کیفیت OCR)")
        for failure in meta.dimension_parse_failures:
            out(f"  · {failure}")

    out("")
    out(meta.orientation_assumption)
    return "\n".join(lines)


def _emit(report: Report, fmt: str, out_path: str | None) -> None:
    text = (
        json.dumps(report.model_dump(), indent=2, sort_keys=True, default=str)
        if fmt == "json"
        else render_text(report)
    )
    if out_path:
        Path(out_path).write_text(text)
        print(f"در {out_path} نوشته شد", file=sys.stderr)
    else:
        print(text)


def cmd_analyze(args: argparse.Namespace) -> int:
    try:
        report = analyze(
            args.image,
            profile=_load_profile(args.profile),
            cache=Cache(args.cache_dir),
            use_cache=not args.no_cache,
            provider=args.provider,
            with_narrative=not args.no_narrative,
            on_progress=_progress(args.verbose),
        )
    except (IngestRejection, PreflightRejection) as exc:
        print("پیش از تحلیل رد شد:", file=sys.stderr)
        for finding in exc.findings:
            print(f"  · [{finding.code}] {finding.message}", file=sys.stderr)
        return 2
    except (MissingCredentials, providers_mod.UnknownProvider) as exc:
        print(str(exc), file=sys.stderr)
        return 3
    _emit(report, args.format, args.out)
    return 0


def cmd_rescore(args: argparse.Namespace) -> int:
    try:
        report = rescore(
            args.sha,
            profile=_load_profile(args.profile),
            cache=Cache(args.cache_dir),
            provider=args.provider,
            with_narrative=not args.no_narrative,
            on_progress=_progress(args.verbose),
        )
    except FileNotFoundError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    except (MissingCredentials, providers_mod.UnknownProvider) as exc:
        print(str(exc), file=sys.stderr)
        return 3
    _emit(report, args.format, args.out)
    return 0


def cmd_parse_dim(args: argparse.Namespace) -> int:
    for text in args.text:
        dimension, reason = parse_dimension_verbose(text)
        if reason:
            print(f"{text!r} ← خوانده نشد ({reason})")
            continue
        # A متراژ parses to an area with no sides, so the empty fields are
        # dropped rather than printed as None.
        parts = [
            f"{name}={value}"
            for name, value in (
                ("عرض", f"{dimension.width_mm}mm" if dimension.width_mm else None),
                ("طول", f"{dimension.length_mm}mm" if dimension.length_mm else None),
                ("مساحت", f"{dimension.area_sqm}m²" if dimension.area_sqm else None),
            )
            if value
        ]
        print(f"{text!r} ← {' '.join(parts)} منبع={dimension.source}")
    return 0


def cmd_providers(args: argparse.Namespace) -> int:
    """What the pipeline would use right now, and what it is missing.

    Free-tier model ids move around, so the point of this command is to answer
    "which key is actually going to serve the next run" without making a call.
    """
    rows = providers_mod.describe()
    if args.format == "json":
        print(json.dumps(rows, indent=2, sort_keys=True))
        return 0

    chain = [row["name"] for row in rows if row["in_chain"]]
    print("زنجیره (به همین ترتیب امتحان می‌شود): " + (" ← ".join(chain) or "خالی"))
    print()
    for row in rows:
        mark = "✓" if row["key_present"] else "·"
        state = "در زنجیره" if row["in_chain"] else (
            "کلید هست، در زنجیره نیست" if row["key_present"] else "بدون کلید"
        )
        print(f"{mark} {row['name']:<11} {state}")
        print(f"    کلید     {row['key_env']}   {row['signup']}")
        print(f"    json     {row['json_mode']}" + (f"   — {row['notes']}" if row["notes"] else ""))
        for role, model in row["models"].items():
            print(f"    {role:<11}{model}")
        print()

    if not chain:
        print("دست‌کم یکی از کلیدهای بالا را تنظیم کنید و دوباره اجرا کنید.")
        print("`fpa parse-dim` و `fpa rescore <sha> --no-narrative` به هیچ کلیدی نیاز ندارند.")
        return 3
    return 0


def _load_draft(path: str):
    from .survey.model import SurveyDraft

    return SurveyDraft.model_validate(json.loads(Path(path).read_text()))


def _save_draft(draft, path: str) -> None:
    Path(path).write_text(
        json.dumps(draft.model_dump(), ensure_ascii=False, indent=2)
    )
    print(f"برداشت در {path} ذخیره شد", file=sys.stderr)


def cmd_survey_new(args: argparse.Namespace) -> int:
    from .survey import session
    from .survey.cliui import TerminalUI

    existing = None
    if args.resume:
        try:
            existing = _load_draft(args.resume)
        except FileNotFoundError:
            print(f"فایل برداشت {args.resume!r} پیدا نشد", file=sys.stderr)
            return 2

    try:
        draft = session.run(TerminalUI(), existing)
    except KeyboardInterrupt:
        print("\nبرداشت نیمه‌کاره رها شد.", file=sys.stderr)
        return 1

    _save_draft(draft, args.out)
    print(f"برای امتیاز: fpa survey score {args.out}", file=sys.stderr)
    return 0


def cmd_survey_check(args: argparse.Namespace) -> int:
    from .survey import checklist

    try:
        draft = _load_draft(args.draft)
    except FileNotFoundError:
        print(f"فایل برداشت {args.draft!r} پیدا نشد", file=sys.stderr)
        return 2

    gaps = checklist.check(draft)
    print(checklist.render(gaps))
    # A non-zero exit when something is genuinely missing, so this is usable as
    # a gate in a script and not only by eye.
    return 1 if any(g.severity == "blocker" for g in gaps) else 0


def _layout_summary(plan, draft) -> str:
    parts = [
        f"مجاورت‌ها {fa.pct(plan.realization_rate)}",
        f"بازشوها {fa.pct(plan.window_rate)}",
    ]
    if plan.hints_total:
        parts.append(f"تثبیت‌ها {fa.num(plan.hints_met)}/{fa.num(plan.hints_total)}")
    return " · ".join(parts)


def cmd_survey_adjust(args: argparse.Namespace) -> int:
    """Pin rooms to outer walls when the automatic schematic gets them wrong.

    Hints only move rectangles. `compile.py` never reads them, so no amount of
    adjusting can change the score — which is the point: this fixes the picture,
    not the findings.
    """
    from .survey import layout as layout_mod
    from .survey.cliui import TerminalUI
    from .survey.model import LayoutHint
    from .survey.script import Choice, WALL_CHOICES

    try:
        draft = _load_draft(args.draft)
    except FileNotFoundError:
        print(f"فایل برداشت {args.draft!r} پیدا نشد", file=sys.stderr)
        return 2

    # Three bedrooms all labelled «اتاق خواب» are indistinguishable in a menu,
    # and picking the wrong one is a silent mistake. Where a name is shared, the
    # id and the area are appended to tell them apart.
    labels: dict[str, int] = {}
    for space in draft.spaces:
        key = fa.space_name(space.label, space.type)
        labels[key] = labels.get(key, 0) + 1

    def name_of(space_id: str) -> str:
        space = draft.by_id(space_id)
        if space is None:
            return space_id
        label = fa.space_name(space.label, space.type)
        if labels.get(label, 0) < 2:
            return label
        area = space.area_sqm or (
            space.width_m * space.length_m
            if space.width_m and space.length_m
            else None
        )
        suffix = f"{space_id}" + (f"، {fa.num(round(area, 1))} م²" if area else "")
        return f"{label} ({suffix})"

    if args.clear:
        draft.layout_hints = []
        _save_draft(draft, args.draft)
        print("همه‌ی تثبیت‌ها برداشته شد.", file=sys.stderr)
        return 0

    # Non-interactive form, for scripts and for repeating a known-good fix.
    if args.pin or args.unpin:
        for token in args.pin or []:
            if "=" not in token:
                print(f"قالب درست: --pin s06=north (دیده شد: {token!r})", file=sys.stderr)
                return 2
            space_id, wall = token.split("=", 1)
            if draft.by_id(space_id) is None:
                print(f"فضایی با شناسه‌ی {space_id!r} در برداشت نیست", file=sys.stderr)
                return 2
            if wall not in {c.value for c in WALL_CHOICES}:
                print(f"جبهه باید یکی از north/south/east/west باشد", file=sys.stderr)
                return 2
            draft.layout_hints = [h for h in draft.layout_hints if h.space_id != space_id]
            draft.layout_hints.append(LayoutHint(space_id=space_id, wall=wall))
        for space_id in args.unpin or []:
            draft.layout_hints = [h for h in draft.layout_hints if h.space_id != space_id]

        plan = layout_mod.build(draft)
        _save_draft(draft, args.draft)
        print(f"  {_layout_summary(plan, draft)}", file=sys.stderr)
        return 0

    # Interactive: lead with the problems, because those are what a hint fixes.
    ui = TerminalUI()
    while True:
        plan = layout_mod.build(draft)
        undrawn = plan.undrawn_windows(draft)

        ui.say(f"چیدمان فعلی: {_layout_summary(plan, draft)}", kind="heading")
        if draft.layout_hints:
            for hint in draft.layout_hints:
                ui.say(f"  ثابت شده: {name_of(hint.space_id)} → {fa.WALL[hint.wall]}")
        if undrawn:
            ui.say("بازشوهایی که جا نشدند:")
            for space_id, wall, count in undrawn:
                ui.say(f"  · {name_of(space_id)} — {fa.num(count)} رو به {fa.WALL[wall]}")
        else:
            ui.say("همه‌ی بازشوها ترسیم شده‌اند.", kind="ok")

        options: list[Choice] = [
            Choice(f"fix:{sid}:{wall}",
                   f"{name_of(sid)} را روی جبهه‌ی {fa.WALL[wall]} ثابت کن")
            for sid, wall, _ in undrawn
        ]
        options += [
            Choice("other", "یک فضای دیگر را روی جبهه‌ای ثابت کن"),
            *([Choice("remove", "یک تثبیت را بردار")] if draft.layout_hints else []),
            Choice("done", "تمام — ذخیره کن"),
        ]

        picked = ui.choose("چه کار کنیم؟", tuple(options))
        if picked in (None, "done"):
            break

        if picked.startswith("fix:"):
            _, space_id, wall = picked.split(":")
        elif picked == "other":
            space_id = ui.choose(
                "کدام فضا؟",
                tuple(Choice(s.id, name_of(s.id)) for s in draft.spaces),
            )
            if space_id is None:
                continue
            wall = ui.choose("روی کدام جبهه؟", WALL_CHOICES)
            if wall is None:
                continue
        else:
            target = ui.choose(
                "کدام تثبیت برداشته شود؟",
                tuple(
                    Choice(h.space_id, f"{name_of(h.space_id)} → {fa.WALL[h.wall]}")
                    for h in draft.layout_hints
                ),
            )
            if target:
                draft.layout_hints = [
                    h for h in draft.layout_hints if h.space_id != target
                ]
            continue

        before = plan
        draft.layout_hints = [h for h in draft.layout_hints if h.space_id != space_id]
        draft.layout_hints.append(LayoutHint(space_id=space_id, wall=wall))
        after = layout_mod.build(draft)

        # The cost is shown rather than hidden: holding one room against a wall
        # routinely costs adjacencies elsewhere, and only the person who saw the
        # flat can judge whether that trade is worth it.
        ui.say(
            f"پیش از تثبیت: {_layout_summary(before, draft)}\n"
            f"پس از تثبیت:  {_layout_summary(after, draft)}"
        )
        if after.realization_rate < before.realization_rate - 0.05:
            ui.say(
                "این تثبیت به قیمت چند در ترسیم‌نشده تمام شد. اگر ارزشش را ندارد، "
                "برش دارید.",
                kind="warning",
            )

    _save_draft(draft, args.draft)
    final = layout_mod.build(draft)
    print(f"  {_layout_summary(final, draft)}", file=sys.stderr)
    print(f"برای دیدن نتیجه: fpa survey render {args.draft}", file=sys.stderr)
    return 0


def cmd_survey_serve(args: argparse.Namespace) -> int:
    """The same walk-through, in a browser, for someone standing in the flat."""
    try:
        import uvicorn
    except ImportError:
        print(
            "لایه‌ی وب نصب نیست.\n  pip install -e \".[web]\"",
            file=sys.stderr,
        )
        return 4

    from .survey.web.app import create_app

    print(
        f"روی http://{args.host}:{args.port} بالا آمد.\n"
        f"برای باز کردن با گوشی، از IP همین دستگاه در شبکه‌ی محلی استفاده کنید.\n"
        f"برداشت‌ها در {args.store} ذخیره می‌شوند.",
        file=sys.stderr,
    )
    uvicorn.run(
        create_app(args.store, tours=args.tours),
        host=args.host, port=args.port, log_level="warning",
    )
    return 0


def cmd_tour_serve(args: argparse.Namespace) -> int:
    """Tours alone, without the survey: the part that faces buyers."""
    try:
        import uvicorn
    except ImportError:
        print("لایه‌ی وب نصب نیست.\n  pip install -e \".[web]\"", file=sys.stderr)
        return 4

    from .tour.store import TourStore, view_id_of
    from .tour.web.app import create_app

    here = args.public_url or f"http://{args.host}:{args.port}"
    print(f"روی {here} بالا آمد. تورها در {args.store} ذخیره می‌شوند.", file=sys.stderr)
    for tour in TourStore(args.store).all():
        if tour.published:
            print(f"  · {tour.title}: {here}/v/{view_id_of(tour.edit_id)}", file=sys.stderr)
    if not os.environ.get("FPA_TOUR_TOKEN"):
        print(
            "هشدار: FPA_TOUR_TOKEN تنظیم نشده و هر کسی که به این آدرس برسد می‌تواند تور "
            "بسازد. پیش از گذاشتن روی اینترنت تنظیمش کنید.",
            file=sys.stderr,
        )
    uvicorn.run(
        create_app(args.store, args.drafts, public_url=args.public_url),
        host=args.host, port=args.port, log_level="warning",
        # TLS ends at the proxy, and the links handed out have to say https.
        proxy_headers=True,
    )
    return 0


def cmd_tour_list(args: argparse.Namespace) -> int:
    """Every tour with its edit link, for when somebody has lost theirs."""
    from .tour.store import TourStore, view_id_of

    tours = TourStore(args.store).all()
    for tour in tours:
        state = "منتشر شده" if tour.published else "پیش‌نویس"
        print(f"{tour.title} · {fa.num(len(tour.scenes))} عکس · {state}")
        print(f"  خریدار   /v/{view_id_of(tour.edit_id)}")
        print(f"  ویرایش   /e/{tour.edit_id}")
    if not tours:
        print("توری در این پوشه نیست.")
    return 0


def cmd_tour_export(args: argparse.Namespace) -> int:
    """One tour as one HTML file that needs no server."""
    from .tour import view
    from .tour.store import TourStore

    store = TourStore(args.store)
    # Either id will do: both links are things people actually have to hand.
    tour = store.by_edit_id(args.id) or store.by_view_id(args.id)
    if tour is None or not tour.scenes:
        print("توری با این شناسه نیست، یا هنوز عکسی ندارد.", file=sys.stderr)
        return 2
    Path(args.out).write_text(view.export(tour, store), encoding="utf-8")
    size = Path(args.out).stat().st_size / 1e6
    print(f"در {args.out} نوشته شد ({fa.num(size)} مگابایت)", file=sys.stderr)
    return 0


def cmd_survey_render(args: argparse.Namespace) -> int:
    from .survey import layout as layout_mod
    from .survey import render as render_mod
    from .survey import text as text_mod

    try:
        draft = _load_draft(args.draft)
    except FileNotFoundError:
        print(f"فایل برداشت {args.draft!r} پیدا نشد", file=sys.stderr)
        return 2

    if (problem := text_mod.requirements_error()) is not None:
        print(problem, file=sys.stderr)
        return 4

    plan = layout_mod.build(draft)
    render_mod.save(draft, args.out, plan)
    print(f"نقشه در {args.out} نوشته شد", file=sys.stderr)
    print(
        f"  مجاورت‌های ترسیم‌شده: {fa.pct(plan.realization_rate)} "
        f"({fa.num(len(plan.realized))} از {fa.num(len(plan.realized) + len(plan.unrealized))})",
        file=sys.stderr,
    )
    if plan.unrealized:
        # Named here rather than on the sheet: room names in the margin get read
        # back as extra rooms by the extraction pass.
        pairs = [
            f"{fa.space_name(draft.by_id(a).label, draft.by_id(a).type)}"
            f" ← {fa.space_name(draft.by_id(b).label, draft.by_id(b).type)}"
            for a, b in plan.unrealized
            if draft.by_id(a) and draft.by_id(b)
        ]
        print("  درهایی که این شماتیک جا نداد:", file=sys.stderr)
        for pair in pairs:
            print(f"    · {pair}", file=sys.stderr)

    undrawn = plan.undrawn_windows(draft)
    if undrawn:
        # Reported for the same reason the doors are: a window that could not be
        # placed is a room that reads as having no daylight, and natural light is
        # counted per habitable room.
        print(
            f"  بازشوها: {fa.pct(plan.window_rate)} ترسیم شد. این‌ها جا نشدند —"
            f" اتاق روی آن جبهه‌ی پوسته نیفتاد:",
            file=sys.stderr,
        )
        for space_id, wall, count in undrawn:
            space = draft.by_id(space_id)
            name = fa.space_name(space.label, space.type) if space else space_id
            print(
                f"    · {name} — {fa.num(count)} بازشو رو به {fa.WALL.get(wall, wall)}",
                file=sys.stderr,
            )

    if args.check:
        # The same gate `analyze` runs, so a sheet that would be rejected is
        # found here rather than after four vision calls.
        from .ingest import ingest as ingest_image

        ingested = ingest_image(args.out)
        print(
            f"  گیت ورودی: ضلع بزرگ {fa.num(ingested.meta.long_edge_px)} پیکسل، "
            f"نسبت {fa.num(ingested.meta.aspect_ratio, 2)}",
            file=sys.stderr,
        )
        for finding in ingested.findings:
            print(f"  ⚠ [{finding.code}] {finding.message}", file=sys.stderr)
        if not ingested.findings:
            print("  ✓ بدون هشدار", file=sys.stderr)
    return 0


def cmd_survey_score(args: argparse.Namespace) -> int:
    """Score a surveyed draft. No image, and no credentials unless --narrative."""
    from .survey.model import SurveyDraft
    from .survey.score import score

    try:
        draft = SurveyDraft.model_validate(json.loads(Path(args.draft).read_text()))
    except FileNotFoundError:
        print(f"فایل برداشت {args.draft!r} پیدا نشد", file=sys.stderr)
        return 2

    client = None
    if args.narrative:
        try:
            client = ExtractionClient(provider=args.provider)
        except (MissingCredentials, providers_mod.UnknownProvider) as exc:
            print(str(exc), file=sys.stderr)
            print(
                "بدون --narrative همین دستور بدون هیچ کلیدی اجرا می‌شود.",
                file=sys.stderr,
            )
            return 3

    report = score(
        draft,
        profile=_load_profile(args.profile),
        client=client,
        on_progress=_progress(args.verbose),
    )
    _emit(report, args.format, args.out)
    return 0


def cmd_eval(args: argparse.Namespace) -> int:
    # The harness ships inside the package rather than in the eval/ directory
    # so that `fpa eval` works from any working directory; eval/ holds only the
    # label corpus.
    from .evalharness import run_eval

    return run_eval(
        corpus=Path(args.corpus),
        runs=args.runs,
        cache_dir=Path(args.cache_dir) if args.cache_dir else config.CACHE_DIR,
        verbose=args.verbose,
        provider=args.provider,
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="fpa", description="تحلیل پلان: استخراج، امتیازدهی، گزارش."
    )
    parser.add_argument(
        "-v", "--verbose", action="store_true", help="چاپ پیشرفت کار روی خروجی خطا"
    )
    parser.add_argument(
        "--cache-dir", default=None, help=f"محل کش خروجی‌ها (پیش‌فرض {config.CACHE_DIR})"
    )
    sub = parser.add_subparsers(dest="command", required=True)

    def add_provider_flag(target: argparse.ArgumentParser) -> None:
        target.add_argument(
            "--provider",
            choices=sorted(providers_mod.PROVIDERS),
            help=(
                "همه‌ی فراخوانی‌ها را به یک سرویس‌دهنده بچسبان، به‌جای چرخیدن روی "
                "کلیدهای رایگانِ تنظیم‌شده (نگاه کنید به `fpa providers`)"
            ),
        )

    analyze_p = sub.add_parser("analyze", help="اجرای کامل پایپ‌لاین روی یک تصویر")
    analyze_p.add_argument("image")
    analyze_p.add_argument("--profile", help="فایل JSON پروفایل خانوار")
    analyze_p.add_argument(
        "--no-cache", action="store_true", help="نادیده گرفتن کش و فراخوانی دوباره‌ی مدل"
    )
    analyze_p.add_argument(
        "--no-narrative", action="store_true", help="رد کردن مرحله‌ی نگارش روایت"
    )
    analyze_p.add_argument("--format", choices=["json", "text"], default="text")
    analyze_p.add_argument("--out", help="نوشتن در فایل به‌جای خروجی استاندارد")
    add_provider_flag(analyze_p)
    analyze_p.set_defaults(func=cmd_analyze)

    rescore_p = sub.add_parser(
        "rescore", help="امتیازدهی دوباره از روی استخراج کش‌شده (بدون فراخوانی تصویری)"
    )
    rescore_p.add_argument("sha", help="sha256 کامل یا ابتدای آن، برای تصویری که کش شده")
    rescore_p.add_argument("--profile", help="فایل JSON پروفایل خانوار")
    rescore_p.add_argument(
        "--no-narrative", action="store_true", help="رد کردن مرحله‌ی نگارش روایت"
    )
    rescore_p.add_argument("--format", choices=["json", "text"], default="text")
    rescore_p.add_argument("--out", help="نوشتن در فایل به‌جای خروجی استاندارد")
    add_provider_flag(rescore_p)
    rescore_p.set_defaults(func=cmd_rescore)

    dim_p = sub.add_parser("parse-dim", help="آزمودن پارسر ابعاد روی یک رشته")
    dim_p.add_argument("text", nargs="+")
    dim_p.set_defaults(func=cmd_parse_dim)

    eval_p = sub.add_parser("eval", help="اجرای هارنس ارزیابی روی مجموعه‌ی برچسب‌خورده")
    eval_p.add_argument("--corpus", default="eval/labels")
    eval_p.add_argument(
        "--runs", type=int, default=3, help="تعداد اجرا به ازای هر تصویر، برای سنجش پایداری"
    )
    add_provider_flag(eval_p)
    eval_p.set_defaults(func=cmd_eval)

    survey_p = sub.add_parser(
        "survey", help="برداشت پلان از روی بازدید، بدون نیاز به تصویر"
    )
    survey_sub = survey_p.add_subparsers(dest="survey_command", required=True)

    survey_new_p = survey_sub.add_parser(
        "new", help="ویزارد تعاملی برداشت — همان‌جا که ایستاده‌اید پر کنید"
    )
    survey_new_p.add_argument(
        "--out", default="survey.json", help="کجا ذخیره شود (پیش‌فرض survey.json)"
    )
    survey_new_p.add_argument(
        "--resume", help="ادامه‌ی یک برداشت نیمه‌کاره از روی فایل"
    )
    survey_new_p.set_defaults(func=cmd_survey_new)

    survey_check_p = survey_sub.add_parser(
        "check", help="چه چیزی از برداشت جا مانده و نبودش چه چیزی را می‌کُشد"
    )
    survey_check_p.add_argument("draft", help="فایل JSON برداشت")
    survey_check_p.set_defaults(func=cmd_survey_check)

    survey_adjust_p = survey_sub.add_parser(
        "adjust", help="اصلاح دستی چیدمان: ثابت کردن یک فضا روی یک جبهه"
    )
    survey_adjust_p.add_argument("draft", help="فایل JSON برداشت")
    survey_adjust_p.add_argument(
        "--pin", action="append", metavar="ID=WALL",
        help="بدون تعامل: مثلاً --pin s06=north (قابل تکرار)",
    )
    survey_adjust_p.add_argument(
        "--unpin", action="append", metavar="ID", help="برداشتن تثبیت یک فضا"
    )
    survey_adjust_p.add_argument(
        "--clear", action="store_true", help="برداشتن همه‌ی تثبیت‌ها"
    )
    survey_adjust_p.set_defaults(func=cmd_survey_adjust)

    survey_serve_p = survey_sub.add_parser(
        "serve", help="اجرای ویزارد در مرورگر (نیازمند اکسترای web)"
    )
    survey_serve_p.add_argument(
        "--host", default="0.0.0.0",
        help="پیش‌فرض روی همه‌ی رابط‌ها، تا با گوشی در شبکه‌ی محلی باز شود",
    )
    survey_serve_p.add_argument("--port", type=int, default=8000)
    survey_serve_p.add_argument(
        "--store", default=".fpa-surveys", help="محل ذخیره‌ی برداشت‌ها"
    )
    survey_serve_p.add_argument(
        "--tours", default=".fpa-tours", help="محل ذخیره‌ی تورهای مجازی"
    )
    survey_serve_p.set_defaults(func=cmd_survey_serve)

    survey_render_p = survey_sub.add_parser(
        "render", help="کشیدن نقشه از روی برداشت (نیازمند اکسترای render)"
    )
    survey_render_p.add_argument("draft", help="فایل JSON برداشت")
    survey_render_p.add_argument("--out", default="plan.png", help="مسیر فایل PNG")
    survey_render_p.add_argument(
        "--check",
        action="store_true",
        help="اجرای گیت ورودی روی تصویر تولیدشده و چاپ نتیجه",
    )
    survey_render_p.set_defaults(func=cmd_survey_render)

    survey_score_p = survey_sub.add_parser(
        "score", help="امتیازدهی یک فایل برداشت (بدون فراخوانی تصویری)"
    )
    survey_score_p.add_argument("draft", help="فایل JSON برداشت")
    survey_score_p.add_argument("--profile", help="فایل JSON پروفایل خانوار")
    survey_score_p.add_argument(
        "--narrative",
        action="store_true",
        help="نگارش روایت فارسی (تنها بخشی که به کلید نیاز دارد)",
    )
    survey_score_p.add_argument("--format", choices=["json", "text"], default="text")
    survey_score_p.add_argument("--out", help="نوشتن در فایل به‌جای خروجی استاندارد")
    add_provider_flag(survey_score_p)
    survey_score_p.set_defaults(func=cmd_survey_score)

    tour_p = sub.add_parser("tour", help="تور مجازی ۳۶۰ درجه")
    tour_sub = tour_p.add_subparsers(dest="tour_command", required=True)

    def add_tour_store(p: argparse.ArgumentParser) -> None:
        p.add_argument("--store", default=".fpa-tours", help="محل ذخیره‌ی تورها")

    tour_serve_p = tour_sub.add_parser(
        "serve", help="صفحه‌ی خریدار و ویرایشگر مشاور (نیازمند اکسترای web)"
    )
    tour_serve_p.add_argument("--host", default="0.0.0.0")
    tour_serve_p.add_argument("--port", type=int, default=8001)
    add_tour_store(tour_serve_p)
    tour_serve_p.add_argument(
        "--drafts", default=None,
        help="محل برداشت‌ها، تا بشود نقشه‌ی تور را از برداشت تازه کرد",
    )
    tour_serve_p.add_argument(
        "--public-url", default=os.environ.get("FPA_TOUR_URL"),
        help="آدرسی که خریدار می‌بیند، مثل https://tour.example.ir",
    )
    tour_serve_p.set_defaults(func=cmd_tour_serve)

    tour_list_p = tour_sub.add_parser("list", help="فهرست تورها با لینک ویرایش")
    add_tour_store(tour_list_p)
    tour_list_p.set_defaults(func=cmd_tour_list)

    tour_export_p = tour_sub.add_parser("export", help="کل یک تور در یک فایل HTML")
    tour_export_p.add_argument("id", help="شناسه‌ی داخل لینک ویرایش یا لینک خریدار")
    tour_export_p.add_argument("--out", default="tour.html")
    add_tour_store(tour_export_p)
    tour_export_p.set_defaults(func=cmd_tour_export)

    providers_p = sub.add_parser(
        "providers", help="نمایش زنجیره‌ی سرویس‌دهنده‌ها، کلیدها و مدل‌های حل‌شده"
    )
    providers_p.add_argument("--format", choices=["json", "text"], default="text")
    providers_p.set_defaults(func=cmd_providers)

    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
