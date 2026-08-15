"""Command line entry point: analyze, rescore, parse-dim, eval."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import config
from .cache import Cache
from .extract import providers as providers_mod
from .extract.client import MissingCredentials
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
    lines: list[str] = []
    out = lines.append

    overall = report.overall
    headline = (
        f"{overall.score}  ({overall.band})"
        if overall.score is not None
        else "no overall score — every category was gated out for insufficient data"
    )
    out(f"Overall livability: {headline}")
    out(f"Image: {report.image.long_edge_px}px long edge · sha {report.sha256[:12]}")
    out("")

    out("Categories")
    for category in report.categories:
        label = category.category.replace("_", " ").title()
        if category.score is None:
            out(f"  {label:<18} —      insufficient data (coverage {category.coverage:.0%})")
            continue
        cap = f"  [capped at {category.capped_at:g}]" if category.capped_at else ""
        out(f"  {label:<18} {category.score:>5.1f}  (coverage {category.coverage:.0%}){cap}")
    out("")

    if report.household_fit:
        fit = report.household_fit
        out("Household fit")
        if fit.score is not None:
            out(f"  Weighted score: {fit.score} ({fit.band})")
        if fit.rule_conflict:
            out(f"  ⚠ {fit.rule_conflict}")
        for sub in fit.sub_scores:
            out(f"  {sub.name.replace('_', ' ').title():<26} {sub.score:>5.1f}")
            for finding in sub.findings:
                out(f"      · {finding}")
            for caveat in sub.caveats:
                out(f"      ! {caveat}")
        if fit.priorities:
            out("  Priorities")
            for item in fit.priorities:
                out(f"    {item.rank}. {item.text}")
        out("")

    if report.null_findings:
        out("What the drawing does not tell us")
        for finding in report.null_findings:
            out(f"  · {finding}")
        out("")

    if report.narrative:
        out("Findings")
        out(report.narrative)
        out("")

    validation = report.narrative_validation
    if validation and validation.get("rejected_sentences"):
        out("Validator")
        for item in validation["rejected_sentences"]:
            out(f"  ✗ dropped (unsupported {', '.join(item['numbers'])}): {item['sentence']}")
        out("")

    meta = report.meta
    if meta.passes:
        out("Cost and latency")
        for entry in meta.passes:
            out(
                f"  {entry.name:<28} {entry.latency_s:>6.2f}s  "
                f"in {entry.input_tokens:>6}  out {entry.output_tokens:>5}  "
                f"think {entry.thinking_tokens:>6}  "
                f"cache-read {entry.cache_read_tokens:>6}  "
                # Which key served the pass: with a chain, two runs of the same
                # plan can disagree because they landed on different models.
                f"{entry.model}"
            )
        out(f"  {'total':<28} {meta.total_latency_s:>6.2f}s")
    if meta.dimension_parse_failures:
        out("")
        out("Dimension parse failures (OCR quality signal)")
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
        print(f"wrote {out_path}", file=sys.stderr)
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
        print("Rejected before analysis:", file=sys.stderr)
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
            print(f"{text!r:<32} -> absent  ({reason})")
        else:
            print(
                f"{text!r:<32} -> width_mm={dimension.width_mm} "
                f"length_mm={dimension.length_mm} area_sqm={dimension.area_sqm} "
                f"source={dimension.source}"
            )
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
    print("Chain (tried in order): " + (" -> ".join(chain) or "none"))
    print()
    for row in rows:
        mark = "✓" if row["key_present"] else "·"
        state = "in chain" if row["in_chain"] else (
            "key set, not in chain" if row["key_present"] else "no key"
        )
        print(f"{mark} {row['name']:<11} {state}")
        print(f"    key      {row['key_env']}   {row['signup']}")
        print(f"    json     {row['json_mode']}" + (f"   — {row['notes']}" if row["notes"] else ""))
        for role, model in row["models"].items():
            print(f"    {role:<11}{model}")
        print()

    if not chain:
        print("Set at least one key above, then re-run. `fpa parse-dim` and")
        print("`fpa rescore <sha> --no-narrative` need no key at all.")
        return 3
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
        prog="fpa", description="Floor plan analysis: extract, score, report."
    )
    parser.add_argument("-v", "--verbose", action="store_true", help="progress to stderr")
    parser.add_argument(
        "--cache-dir", default=None, help=f"artifact cache (default {config.CACHE_DIR})"
    )
    sub = parser.add_subparsers(dest="command", required=True)

    def add_provider_flag(target: argparse.ArgumentParser) -> None:
        target.add_argument(
            "--provider",
            choices=sorted(providers_mod.PROVIDERS),
            help=(
                "pin every call to one provider instead of chaining across "
                "whichever free keys are set (see `fpa providers`)"
            ),
        )

    analyze_p = sub.add_parser("analyze", help="run the full pipeline against an image")
    analyze_p.add_argument("image")
    analyze_p.add_argument("--profile", help="household profile JSON")
    analyze_p.add_argument("--no-cache", action="store_true", help="force fresh model calls")
    analyze_p.add_argument(
        "--no-narrative", action="store_true", help="skip narrative generation"
    )
    analyze_p.add_argument("--format", choices=["json", "text"], default="text")
    analyze_p.add_argument("--out", help="write to a file instead of stdout")
    add_provider_flag(analyze_p)
    analyze_p.set_defaults(func=cmd_analyze)

    rescore_p = sub.add_parser(
        "rescore", help="recompute scoring from cached extraction (no vision calls)"
    )
    rescore_p.add_argument("sha", help="full or prefix sha256 of a cached image")
    rescore_p.add_argument("--profile", help="household profile JSON")
    rescore_p.add_argument(
        "--no-narrative", action="store_true", help="skip narrative generation"
    )
    rescore_p.add_argument("--format", choices=["json", "text"], default="text")
    rescore_p.add_argument("--out", help="write to a file instead of stdout")
    add_provider_flag(rescore_p)
    rescore_p.set_defaults(func=cmd_rescore)

    dim_p = sub.add_parser("parse-dim", help="debug the dimension normalizer")
    dim_p.add_argument("text", nargs="+")
    dim_p.set_defaults(func=cmd_parse_dim)

    eval_p = sub.add_parser("eval", help="run the eval harness against a labelled corpus")
    eval_p.add_argument("--corpus", default="eval/labels")
    eval_p.add_argument("--runs", type=int, default=3, help="runs per image for stability")
    add_provider_flag(eval_p)
    eval_p.set_defaults(func=cmd_eval)

    providers_p = sub.add_parser(
        "providers", help="show the provider chain, keys, and resolved models"
    )
    providers_p.add_argument("--format", choices=["json", "text"], default="text")
    providers_p.set_defaults(func=cmd_providers)

    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
