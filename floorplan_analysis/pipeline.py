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
from typing import Any, Callable

from . import derive, narrative as narrative_mod, report as report_mod
from .cache import Cache
from .extract.client import ExtractionClient
from .extract.passes import run_all
from .ingest import Ingested, ingest
from .normalize import DimensionLog
from .schemas import (
    ImageMeta,
    IngestFinding,
    PassA,
    PassB,
    PassC,
    Profile,
    Report,
    RunMeta,
)
from .scoring.categories import score_all
from .scoring.household import evaluate as evaluate_fit
from .scoring.overall import overall as compute_overall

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
    if use_cache:
        pass_a = cache.load_model(sha, "pass_a", PassA)
        pass_b = cache.load_model(sha, "pass_b", PassB)
        pass_c = cache.load_model(sha, "pass_c", PassC)
        if pass_a and pass_b and pass_c:
            note("using cached extraction")
            return pass_a, pass_b, pass_c

    artifacts = run_all(client, ingested, on_progress=note)
    cache.save(sha, "preflight", artifacts["preflight"])
    cache.save(sha, "pass_a", artifacts["pass_a"])
    cache.save(sha, "pass_b", artifacts["pass_b"])
    cache.save(sha, "pass_c", artifacts["pass_c"])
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

    note("scoring categories")
    categories = score_all(ctx)
    overall = compute_overall(categories)

    fit = None
    if profile is not None:
        note("scoring household fit")
        fit = evaluate_fit(ctx, categories, profile, overall.score)

    null_findings = report_mod.collect_null_findings(ctx, categories, ingest_findings)

    text: str | None = None
    validation: dict[str, Any] | None = None
    if client is not None:
        note("generating narrative")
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
                f"validator dropped {len(result.rejected_sentences)} sentence(s) "
                f"containing numbers with no provenance in the data"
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

    ingested = ingest(image_path)
    note(f"ingested {ingested.meta.long_edge_px}px image, sha {ingested.sha256[:12]}")
    for warning in ingested.warnings:
        note(f"warning: {warning.message}")

    key = profile_key(profile)
    if use_cache:
        cached = cache.load(ingested.sha256, key)
        if cached is not None:
            note("returning cached report (identical bytes, identical report)")
            return Report.model_validate(cached)

    cache.save(ingested.sha256, "image", ingested.meta)
    cache.save(
        ingested.sha256,
        "ingest_findings",
        [f.model_dump() for f in ingested.findings],
    )

    # Constructed here rather than at the top of the function so that a cached
    # report still costs no credentials at all.
    client = client or ExtractionClient(provider=provider)
    note(f"provider chain: {' -> '.join(client.providers)}")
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
            f"no cached extraction for {sha!r} in {cache.root}; run `fpa analyze` first"
        )

    raw_findings = cache.load(resolved, "ingest_findings") or []
    findings = [IngestFinding.model_validate(f) for f in raw_findings]

    note(f"rescoring {resolved[:12]} from cached extraction")
    if with_narrative:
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
