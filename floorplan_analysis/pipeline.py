"""Orchestration: ingest -> extract -> derive -> score -> narrate -> assemble.

`analyze` runs the whole chain against an image. `rescore` replays everything
downstream of extraction from cached artifacts, which is the loop you actually
want when tuning scoring rules — it costs one cheap narrative call instead of
four vision calls, or nothing at all with narrative disabled.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable

from . import derive, narrative as narrative_mod, report as report_mod
from .cache import Cache
from .normalize import DimensionLog
from .schemas import (
    ImageMeta,
    IngestFinding,
    PassA,
    PassB,
    PassC,
    Preflight,
    Profile,
    Report,
    RunMeta,
)
from .scoring.categories import score_all
from .scoring.household import evaluate as evaluate_fit
from .scoring.overall import overall as compute_overall

if TYPE_CHECKING:  # pragma: no cover
    # Deliberately not imported at module scope. `score_passes` takes a client
    # only to add the narrative, so scoring an already-extracted plan — which is
    # what the survey path does — needs no provider stack at all. Importing it
    # here would put google-genai and httpx behind every `import pipeline`.
    from .extract.client import ExtractionClient
    from .ingest import Ingested

Progress = Callable[[str], None] | None


def _noop(_: str) -> None:
    return None


def profile_key(profile: Profile | None) -> str:
    """Reports are cached per profile, since the profile changes the fit score."""
    if profile is None:
        return "report"
    digest = hashlib.sha256(
        json.dumps(profile.model_dump(), sort_keys=True).encode()
    ).hexdigest()[:12]
    return f"report.{digest}"


def _extract(
    client: ExtractionClient,
    ingested: Ingested,
    cache: Cache,
    use_cache: bool,
    note: Callable[[str], None],
) -> tuple[PassA, PassB, PassC]:
    sha = ingested.sha256
    known: dict[str, Any] = {}
    if use_cache:
        pass_a = cache.load_model(sha, "pass_a", PassA)
        pass_b = cache.load_model(sha, "pass_b", PassB)
        pass_c = cache.load_model(sha, "pass_c", PassC)
        if pass_a and pass_b and pass_c:
            note("استفاده از استخراج کش‌شده")
            return pass_a, pass_b, pass_c
        # Partial cache: whatever survived an earlier run that died part way is
        # handed back to the chain so those passes are not paid for twice. A
        # failed run used to leave nothing at all behind.
        known = {
            name: artifact
            for name, artifact in (
                ("preflight", cache.load_model(sha, "preflight", Preflight)),
                ("pass_a", pass_a),
                ("pass_b", pass_b),
                ("pass_c", pass_c),
            )
            if artifact is not None
        }

    # Local, and below the cache check on purpose: a fully cached extraction
    # returns above without ever loading the provider stack.
    from .extract.passes import run_all

    # Written the instant each pass lands rather than after all four, so a
    # failure late in the chain does not discard what was already paid for.
    artifacts = run_all(
        client,
        ingested,
        on_progress=note,
        on_artifact=lambda name, artifact: cache.save(sha, name, artifact),
        known=known,
    )
    return artifacts["pass_a"], artifacts["pass_b"], artifacts["pass_c"]


def _score_and_assemble(
    *,
    pass_a: PassA,
    pass_b: PassB,
    pass_c: PassC,
    image: ImageMeta,
    ingest_findings: list[IngestFinding],
    profile: Profile | None,
    client: ExtractionClient | None,
    passes_meta: list,
    latency: float,
    note: Callable[[str], None],
) -> Report:
    log = DimensionLog()
    ctx = derive.build(pass_a, pass_b, pass_c, log)

    note("امتیازدهی دسته‌ها")
    categories = score_all(ctx)
    overall = compute_overall(categories)

    fit = None
    if profile is not None:
        note("امتیازدهی تناسب با خانوار")
        fit = evaluate_fit(ctx, categories, profile, overall.score)

    null_findings = report_mod.collect_null_findings(ctx, categories, ingest_findings)

    text: str | None = None
    validation: dict[str, Any] | None = None
    if client is not None:
        note("نگارش روایت")
        payload = narrative_mod.build_payload(
            plan=ctx.pass_a.plan,
            derived=ctx.derived,
            categories=categories,
            overall=overall,
            household_fit=fit,
            null_findings=null_findings,
            ingest_warnings=[f.message for f in ingest_findings],
        )
        text, result = narrative_mod.generate(client, payload, null_findings)
        validation = result.as_dict()
        if result.rejected_sentences:
            note(
                f"اعتبارسنج {len(result.rejected_sentences)} جمله را که عدد بی‌پشتوانه "
                f"داشتند حذف کرد"
            )

    meta = RunMeta(
        passes=list(passes_meta),
        dimension_parse_failures=log.failures,
        total_latency_s=round(latency, 3),
        orientation_assumption=report_mod.orientation_assumption(
            ctx.pass_a.plan.north_arrow_present
        ),
    )

    return report_mod.assemble(
        ctx=ctx,
        image=image,
        ingest_findings=ingest_findings,
        categories=categories,
        overall=overall,
        household_fit=fit,
        null_findings=null_findings,
        narrative=text,
        narrative_validation=validation,
        meta=meta,
    )


def score_passes(
    pass_a: PassA,
    pass_b: PassB,
    pass_c: PassC,
    *,
    image: ImageMeta,
    ingest_findings: list[IngestFinding] | None = None,
    profile: Profile | None = None,
    client: ExtractionClient | None = None,
    on_progress: Progress = None,
) -> Report:
    """Score an extraction that did not come from this pipeline's vision passes.

    The survey wizard builds the three pass models from what a visitor answered
    rather than from an image, and everything downstream — derivation, scoring,
    the null findings, the report — applies unchanged. Exposed as a named entry
    point so that path does not have to reach for a private function.

    With `client` left as None there is no model call anywhere in here, so this
    runs without credentials.
    """
    return _score_and_assemble(
        pass_a=pass_a,
        pass_b=pass_b,
        pass_c=pass_c,
        image=image,
        ingest_findings=list(ingest_findings or []),
        profile=profile,
        client=client,
        passes_meta=client.passes if client else [],
        latency=client.total_latency_s if client else 0.0,
        note=on_progress or _noop,
    )


def analyze(
    image_path: str | Path,
    *,
    profile: Profile | None = None,
    cache: Cache | None = None,
    use_cache: bool = True,
    client: ExtractionClient | None = None,
    provider: str | None = None,
    with_narrative: bool = True,
    on_progress: Progress = None,
) -> Report:
    note = on_progress or _noop
    cache = cache or Cache()

    # Local: reading an image is the one thing that needs Pillow, and scoring an
    # already-extracted plan never gets here.
    from .ingest import ingest

    ingested = ingest(image_path)
    note(f"تصویر با ضلع بزرگ {ingested.meta.long_edge_px} پیکسل خوانده شد، sha {ingested.sha256[:12]}")
    for warning in ingested.warnings:
        note(f"هشدار: {warning.message}")

    key = profile_key(profile)
    if use_cache:
        # `load_model` rather than a bare load: a report written before a schema
        # change — a new derived field, a new space type — has to be a cache
        # miss, not a crash on the way to returning it. Extraction is still
        # cached separately, so the re-run costs scoring, not vision calls.
        cached = cache.load_model(ingested.sha256, key, Report)
        if cached is not None:
            note("گزارش کش‌شده برگردانده شد (بایت یکسان، گزارش یکسان)")
            return cached

    cache.save(ingested.sha256, "image", ingested.meta)
    cache.save(
        ingested.sha256,
        "ingest_findings",
        [f.model_dump() for f in ingested.findings],
    )

    # Constructed here rather than at the top of the function so that a cached
    # report still costs no credentials at all — and imported here for the same
    # reason, so that a cached report costs no provider stack either.
    from .extract.client import ExtractionClient

    client = client or ExtractionClient(provider=provider)
    note(f"زنجیره‌ی سرویس‌دهنده: {' ← '.join(client.providers)}")
    pass_a, pass_b, pass_c = _extract(client, ingested, cache, use_cache, note)

    report = _score_and_assemble(
        pass_a=pass_a,
        pass_b=pass_b,
        pass_c=pass_c,
        image=ingested.meta,
        ingest_findings=ingested.findings,
        profile=profile,
        client=client if with_narrative else None,
        passes_meta=client.passes,
        latency=client.total_latency_s,
        note=note,
    )
    cache.save(ingested.sha256, key, report)
    return report


def rescore(
    sha: str,
    *,
    profile: Profile | None = None,
    cache: Cache | None = None,
    client: ExtractionClient | None = None,
    provider: str | None = None,
    with_narrative: bool = True,
    on_progress: Progress = None,
) -> Report:
    """Replay scoring from cached extraction. No vision calls."""
    note = on_progress or _noop
    cache = cache or Cache()

    resolved = sha if cache.has(sha, "pass_a") else (cache.resolve(sha) or sha)
    pass_a = cache.load_model(resolved, "pass_a", PassA)
    pass_b = cache.load_model(resolved, "pass_b", PassB)
    pass_c = cache.load_model(resolved, "pass_c", PassC)
    image = cache.load_model(resolved, "image", ImageMeta)
    if not (pass_a and pass_b and pass_c and image):
        raise FileNotFoundError(
            f"برای {sha!r} استخراج کش‌شده‌ای در {cache.root} نیست؛ اول `fpa analyze` را اجرا کنید"
        )

    raw_findings = cache.load(resolved, "ingest_findings") or []
    findings = [IngestFinding.model_validate(f) for f in raw_findings]

    note(f"امتیازدهی دوباره‌ی {resolved[:12]} از روی استخراج کش‌شده")
    if with_narrative:
        # Only the narrative needs a model, so `rescore(..., with_narrative=False)`
        # stays credential-free and provider-free.
        from .extract.client import ExtractionClient

        client = client or ExtractionClient(provider=provider)
    else:
        client = None

    report = _score_and_assemble(
        pass_a=pass_a,
        pass_b=pass_b,
        pass_c=pass_c,
        image=image,
        ingest_findings=findings,
        profile=profile,
        client=client,
        passes_meta=client.passes if client else [],
        latency=client.total_latency_s if client else 0.0,
        note=note,
    )
    cache.save(resolved, profile_key(profile), report)
    return report
