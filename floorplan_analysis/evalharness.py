"""Spec section 6: the eval harness. Build this before tuning prompts.

Metrics per run: room recall/precision, label accuracy, dimension-string exact
match, adjacency F1, and score stability across repeated runs of the same image.
Cost and latency are aggregated per pass from the report metadata.

The harness exits non-zero when score stability regresses past the target, so it
can gate a build. Reproducibility is the product promise; a build that quietly
loses it should fail.

Label format — one JSON file per image in the corpus directory:

    {
      "image": "plans/house-01.jpg",
      "rooms": [
        {"type": "bedroom", "label": "MASTER SUITE", "dimension_text": "12'-4\\" X 13'-0\\""},
        {"type": "kitchen", "label": "KITCHEN", "dimension_text": null}
      ],
      "adjacencies": [["MASTER SUITE", "HALL"], ["KITCHEN", "DINING"]]
    }

`image` is resolved relative to the label file. `dimension_text` is null when
the plan prints no dimension for that room — that is a legitimate label, and
scoring it as a miss would punish the extractor for being right.
"""

from __future__ import annotations

import json
import re
import statistics
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import config
from .cache import Cache
from .pipeline import analyze
from .schemas import PassA, PassB, Report


def _norm(text: str | None) -> str:
    if text is None:
        return ""
    return re.sub(r"\s+", " ", text).strip().upper()


@dataclass
class ExtractionMetrics:
    room_recall: float | None = None
    room_precision: float | None = None
    label_accuracy: float | None = None
    dimension_exact_match: float | None = None
    adjacency_f1: float | None = None
    matched: int = 0
    labelled: int = 0
    extracted: int = 0


@dataclass
class ImageResult:
    name: str
    extraction: ExtractionMetrics
    scores: list[float] = field(default_factory=list)
    stability_sigma: float | None = None
    latency_s: list[float] = field(default_factory=list)
    input_tokens: int = 0
    output_tokens: int = 0
    thinking_tokens: int = 0
    cache_read_tokens: int = 0
    dimension_failures: int = 0
    errors: list[str] = field(default_factory=list)


def _f1(true_positives: int, predicted: int, actual: int) -> float | None:
    if predicted == 0 and actual == 0:
        return None
    precision = true_positives / predicted if predicted else 0.0
    recall = true_positives / actual if actual else 0.0
    if precision + recall == 0:
        return 0.0
    return round(2 * precision * recall / (precision + recall), 3)


def score_extraction(labels: dict[str, Any], pass_a: PassA, pass_b: PassB) -> ExtractionMetrics:
    """Match extracted rooms to hand labels, then measure.

    Matching is two-stage: exact normalised label first, then by type among
    whatever is left. Matching only on label would score an unlabelled-but-
    correctly-typed room as a total miss, which is not what happened.
    """
    truth = list(labels.get("rooms", []))
    predicted = list(pass_a.spaces)

    unmatched_truth = list(truth)
    unmatched_pred = list(predicted)
    pairs: list[tuple[dict[str, Any], Any]] = []

    for room in list(unmatched_truth):
        target = _norm(room.get("label"))
        if not target:
            continue
        for space in unmatched_pred:
            if _norm(space.label_verbatim) == target:
                pairs.append((room, space))
                unmatched_truth.remove(room)
                unmatched_pred.remove(space)
                break

    for room in list(unmatched_truth):
        for space in unmatched_pred:
            if space.type == room.get("type"):
                pairs.append((room, space))
                unmatched_truth.remove(room)
                unmatched_pred.remove(space)
                break

    matched = len(pairs)
    metrics = ExtractionMetrics(
        matched=matched, labelled=len(truth), extracted=len(predicted)
    )
    if truth:
        metrics.room_recall = round(matched / len(truth), 3)
    if predicted:
        metrics.room_precision = round(matched / len(predicted), 3)

    labelled_pairs = [(r, s) for r, s in pairs if r.get("label")]
    if labelled_pairs:
        correct = sum(
            1 for r, s in labelled_pairs if _norm(r["label"]) == _norm(s.label_verbatim)
        )
        metrics.label_accuracy = round(correct / len(labelled_pairs), 3)

    # A room the plan does not dimension is scored on returning null, not on
    # inventing a string.
    dimension_pairs = [(r, s) for r, s in pairs if "dimension_text" in r]
    if dimension_pairs:
        correct = sum(
            1
            for r, s in dimension_pairs
            if _norm(r["dimension_text"]) == _norm(s.dimension_text)
        )
        metrics.dimension_exact_match = round(correct / len(dimension_pairs), 3)

    truth_adjacency = {
        frozenset((_norm(a), _norm(b))) for a, b in labels.get("adjacencies", [])
    }
    if truth_adjacency or pass_b.openings:
        by_id = {s.id: _norm(s.label_verbatim) for s in pass_a.spaces}
        predicted_adjacency = {
            frozenset((by_id.get(o.from_, o.from_), by_id.get(o.to, o.to)))
            for o in pass_b.openings
        }
        overlap = len(truth_adjacency & predicted_adjacency)
        metrics.adjacency_f1 = _f1(
            overlap, len(predicted_adjacency), len(truth_adjacency)
        )

    return metrics


def _accumulate(result: ImageResult, report: Report) -> None:
    if report.overall.score is not None:
        result.scores.append(report.overall.score)
    result.latency_s.append(report.meta.total_latency_s)
    for entry in report.meta.passes:
        result.input_tokens += entry.input_tokens
        result.output_tokens += entry.output_tokens
        result.thinking_tokens += entry.thinking_tokens
        result.cache_read_tokens += entry.cache_read_tokens
    result.dimension_failures = len(report.meta.dimension_parse_failures)


def evaluate_image(
    label_path: Path, runs: int, cache: Cache, verbose: bool, provider: str | None = None
) -> ImageResult:
    labels = json.loads(label_path.read_text())
    image_path = (label_path.parent / labels["image"]).resolve()
    result = ImageResult(name=label_path.stem, extraction=ExtractionMetrics())

    if runs <= 0:
        # Offline mode: score whatever extraction is already cached.
        for sha in cache.list_shas():
            pass_a = cache.load_model(sha, "pass_a", PassA)
            pass_b = cache.load_model(sha, "pass_b", PassB)
            if pass_a and pass_b:
                result.extraction = score_extraction(labels, pass_a, pass_b)
                break
        else:
            result.errors.append("برای ارزیابی آفلاین، استخراج کش‌شده‌ای در دسترس نیست")
        return result

    if not image_path.is_file():
        result.errors.append(f"تصویر پیدا نشد: {image_path}")
        return result

    for run in range(runs):
        try:
            # Every run after the first must miss the cache, or "stability"
            # would just be measuring that the cache works.
            report = analyze(
                image_path,
                cache=cache,
                use_cache=(run == 0),
                provider=provider,
                with_narrative=False,
                on_progress=(lambda m: print(f"    {m}")) if verbose else None,
            )
        except Exception as exc:  # noqa: BLE001 - one bad image must not stop the sweep
            result.errors.append(f"اجرای {run + 1}: {exc}")
            continue

        _accumulate(result, report)
        if run == 0:
            pass_a = cache.load_model(report.sha256, "pass_a", PassA)
            pass_b = cache.load_model(report.sha256, "pass_b", PassB)
            if pass_a and pass_b:
                result.extraction = score_extraction(labels, pass_a, pass_b)

    if len(result.scores) >= 2:
        result.stability_sigma = round(statistics.pstdev(result.scores), 3)
    return result


def _mean(values: list[float]) -> float | None:
    usable = [v for v in values if v is not None]
    return round(statistics.mean(usable), 3) if usable else None


def run_eval(
    corpus: Path,
    runs: int,
    cache_dir: Path,
    verbose: bool = False,
    provider: str | None = None,
) -> int:
    label_files = sorted(corpus.glob("*.json"))
    if not label_files:
        print(f"هیچ فایل برچسبی در {corpus} نیست")
        return 2

    cache = Cache(cache_dir)
    # Stability is a property of one model. Left unpinned across a chain, a
    # sigma would be measuring the gap between two providers instead.
    if provider:
        print(f"چسبیده به سرویس‌دهنده: {provider}")
    results = [evaluate_image(p, runs, cache, verbose, provider) for p in label_files]

    # نام ستون‌ها انگلیسی می‌ماند: عرضِ ثابتِ جدول با متن فارسی به هم می‌ریزد،
    # و این خروجی برای توسعه‌دهنده است نه مشتری.
    print(f"\n{'image':<24} {'recall':>7} {'prec':>7} {'label':>7} {'dim':>7} {'adjF1':>7} {'sigma':>7}")
    print("-" * 72)
    for result in results:
        metrics = result.extraction

        def fmt(value: float | None) -> str:
            return f"{value:>7.3f}" if value is not None else f"{'—':>7}"

        print(
            f"{result.name:<24}"
            f"{fmt(metrics.room_recall)}{fmt(metrics.room_precision)}"
            f"{fmt(metrics.label_accuracy)}{fmt(metrics.dimension_exact_match)}"
            f"{fmt(metrics.adjacency_f1)}{fmt(result.stability_sigma)}"
        )
        for error in result.errors:
            print(f"  ! {error}")

    print("-" * 72)
    print("میانگین مجموعه")
    for name, values in (
        ("بازیابی فضاها", [r.extraction.room_recall for r in results]),
        ("دقت فضاها", [r.extraction.room_precision for r in results]),
        ("درستی برچسب", [r.extraction.label_accuracy for r in results]),
        ("تطابق دقیق ابعاد", [r.extraction.dimension_exact_match for r in results]),
        ("F1 مجاورت", [r.extraction.adjacency_f1 for r in results]),
    ):
        print(f"  {name:<24} {_mean([v for v in values if v is not None])}")

    total_in = sum(r.input_tokens for r in results)
    total_out = sum(r.output_tokens for r in results)
    total_thought = sum(r.thinking_tokens for r in results)
    total_cached = sum(r.cache_read_tokens for r in results)
    latencies = [v for r in results for v in r.latency_s]
    if latencies:
        print(f"  میانگین زمان هر گزارش: {_mean(latencies)}s")
        print(
            f"  توکن ورودی/خروجی/تفکر/کش‌شده: "
            f"{total_in} / {total_out} / {total_thought} / {total_cached}"
        )
    failures = sum(r.dimension_failures for r in results)
    print(f"  ابعادی که خوانده نشد: {failures}")

    sigmas = [r.stability_sigma for r in results if r.stability_sigma is not None]
    if not sigmas:
        print("\nسنجش پایداری انجام نشد (به --runs ۲ یا بیشتر نیاز است)")
        return 0

    worst = max(sigmas)
    print(f"\nپایداری امتیاز: بدترین سیگما {worst}، هدف < {config.STABILITY_SIGMA_TARGET}")
    if worst >= config.STABILITY_SIGMA_TARGET:
        print("ناموفق: پایداری امتیاز از هدف عقب‌تر رفت")
        return 1
    print("موفق")
    return 0
