"""End-to-end pipeline and client behaviour, driven by a fake model client."""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest
from google import genai
from google.genai import types
from PIL import Image

from floorplan_analysis.cache import Cache
from floorplan_analysis.extract import prompts
from floorplan_analysis.extract.client import (
    ExtractionClient,
    ExtractionError,
    MissingCredentials,
    ModelRefusal,
    ensure_credentials,
    gemini_schema,
)
from floorplan_analysis.extract.passes import PreflightRejection
from floorplan_analysis.ingest import sha256_bytes
from floorplan_analysis.pipeline import analyze, rescore
from floorplan_analysis.schemas import BBox, PassA, Profile

from .fake_client import FakeError, FakeGemini, FakeInteraction
from .fixtures.synthetic_plan import plan

_PASS_A_PAYLOAD = plan()[0].model_dump(by_alias=True)


@pytest.fixture
def image(tmp_path):
    path = tmp_path / "plan.jpg"
    Image.new("RGB", (2400, 1800), "white").save(path, format="JPEG")
    return path


@pytest.fixture
def cache(tmp_path):
    return Cache(tmp_path / "cache")


# --- Schema generation -------------------------------------------------------


def test_gemini_schema_closes_every_object():
    schema = gemini_schema(PassA)

    def check(node):
        if isinstance(node, dict):
            if "properties" in node:
                assert node["additionalProperties"] is False
                assert set(node["required"]) == set(node["properties"])
            for value in node.values():
                check(value)
        elif isinstance(node, list):
            for item in node:
                check(item)

    check(schema)


def test_gemini_schema_strips_only_the_unsupported_keywords():
    from pydantic import Field

    class Constrained(BBox):
        code: str = Field(pattern=r"^[a-z]+$", default="x")
        count: int = Field(ge=1, le=9, multiple_of=3)

    text = str(gemini_schema(Constrained))
    for unsupported in ("pattern", "multipleOf", "default"):
        assert unsupported not in text
    # These are part of the accepted subset and are worth keeping: they tell the
    # model what a valid answer looks like.
    assert "minimum" in text
    assert "maximum" in text


def test_gemini_schema_keeps_nested_model_references():
    """Pass A nests SpaceInventory inside PassA; $defs/$ref carry that."""
    schema = gemini_schema(PassA)
    assert "$defs" in schema
    assert "$ref" in str(schema["properties"]["spaces"])


def test_aliased_field_uses_the_wire_name():
    from floorplan_analysis.schemas import Opening

    schema = gemini_schema(Opening)
    assert "from" in schema["properties"]
    assert "from_" not in schema["properties"]


# --- Client behaviour --------------------------------------------------------


class RefusingClient:
    class interactions:  # noqa: N801
        @staticmethod
        def create(**_):
            return FakeInteraction(
                status="failed",
                errors=[FakeError(code="cyber", message="blocked by safety policy")],
            )


class TruncatingClient:
    class interactions:  # noqa: N801
        @staticmethod
        def create(**_):
            return FakeInteraction(output_text="{", status="incomplete")


def test_refusal_is_raised_before_content_is_read():
    client = ExtractionClient(RefusingClient())
    with pytest.raises(ModelRefusal) as excinfo:
        client.call(name="t", system="s", content=[], output_model=PassA)
    assert excinfo.value.category == "cyber"


def test_truncated_response_is_a_clear_error_not_a_parse_failure():
    client = ExtractionClient(TruncatingClient())
    with pytest.raises(ExtractionError, match="سقف"):
        client.call(name="t", system="s", content=[], output_model=PassA)


def stubbed_client(responses):
    """A real genai client wired to a stub transport, so the SDK's own error
    classes and body parsing are what the retry logic actually meets."""
    seen = []

    def handler(request):
        seen.append(request)
        status, body = responses[min(len(seen) - 1, len(responses) - 1)]
        return httpx.Response(status, json=body)

    client = genai.Client(
        api_key="stub",
        http_options=types.HttpOptions(
            client_args={"transport": httpx.MockTransport(handler)}
        ),
    )
    return client, seen


_QUOTA = (
    429,
    {
        "error": {
            "code": 429,
            "status": "RESOURCE_EXHAUSTED",
            "message": "quota exceeded",
            "details": [
                {
                    "@type": "type.googleapis.com/google.rpc.RetryInfo",
                    "retryDelay": "17s",
                }
            ],
        }
    },
)
_OK = (
    200,
    {
        "status": "completed",
        "usage": {},
        "steps": [
            {
                "type": "model_output",
                "content": [{"type": "text", "text": json.dumps(_PASS_A_PAYLOAD)}],
            }
        ],
    },
)


def test_free_tier_rate_limiting_is_retried_not_fatal(monkeypatch):
    """A 429 is the expected cost of a free key, not a failed run."""
    slept = []
    monkeypatch.setattr(
        "floorplan_analysis.extract.client.time.sleep", lambda s: slept.append(s)
    )
    # Four 429s exhaust the SDK's own retry; the fifth request is ours.
    client, seen = stubbed_client([_QUOTA] * 4 + [_OK])
    result = ExtractionClient(client).call(
        name="pass_a", system=prompts.PASS_A, content=[], output_model=PassA
    )
    assert result.plan.level == _PASS_A_PAYLOAD["plan"]["level"]
    assert len(seen) == 5
    # The server said 17s. The SDK's own backoff tops out under 2s, which is not
    # long enough for a per-minute quota — that gap is why this layer exists.
    assert max(slept) >= 17


def test_a_request_error_that_is_not_a_rate_limit_is_not_retried(monkeypatch):
    monkeypatch.setattr("floorplan_analysis.extract.client.time.sleep", lambda _: None)
    bad_schema = (400, {"error": {"code": 400, "status": "INVALID_ARGUMENT"}})
    client, seen = stubbed_client([bad_schema])
    with pytest.raises(Exception) as excinfo:
        ExtractionClient(client).call(
            name="pass_a", system=prompts.PASS_A, content=[], output_model=PassA
        )
    assert excinfo.value.status_code == 400
    # One trip out, no backoff spent on an error that will never come good.
    assert len(seen) == 1


def test_an_unknown_effort_level_is_caught_before_the_request():
    fake = FakeGemini()
    with pytest.raises(ExtractionError, match="سطح‌های معتبر"):
        ExtractionClient(fake).call(
            name="pass_a",
            system=prompts.PASS_A,
            content=[],
            output_model=PassA,
            effort="maximum",
        )
    assert fake.calls == []


def test_missing_credentials_fail_early_with_a_usable_message(monkeypatch):
    """Better than an SDK error several passes into an expensive run."""
    for name in ("GEMINI_API_KEY", "GOOGLE_API_KEY"):
        monkeypatch.delenv(name, raising=False)

    with pytest.raises(MissingCredentials, match="aistudio.google.com/apikey"):
        ensure_credentials()


def test_either_key_spelling_is_accepted(monkeypatch):
    for present in ("GEMINI_API_KEY", "GOOGLE_API_KEY"):
        for name in ("GEMINI_API_KEY", "GOOGLE_API_KEY"):
            monkeypatch.delenv(name, raising=False)
        monkeypatch.setenv(present, "k")
        ensure_credentials()  # must not raise


def test_an_injected_client_never_needs_credentials(monkeypatch):
    """Tests and embedders supply their own client; the guard is for the CLI."""
    for name in ("GEMINI_API_KEY", "GOOGLE_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    assert ExtractionClient(FakeGemini()) is not None


def test_usage_and_latency_are_captured_per_pass():
    client = ExtractionClient(FakeGemini())
    client.call(name="pass_a", system=prompts.PASS_A, content=[], output_model=PassA)
    assert len(client.passes) == 1
    entry = client.passes[0]
    assert entry.name == "pass_a"
    assert entry.input_tokens == 1200
    assert entry.cache_read_tokens == 800
    assert entry.thinking_tokens == 450
    assert entry.latency_s >= 0


def test_system_prompt_is_sent_verbatim_so_implicit_caching_can_hit():
    """Caching is implicit, so the byte-stable system instruction is the lever."""
    fake = FakeGemini()
    ExtractionClient(fake).call(
        name="pass_a", system=prompts.PASS_A, content=[], output_model=PassA
    )
    assert fake.calls[0]["system_instruction"] == prompts.PASS_A
    assert fake.calls[0]["store"] is False


# --- Full pipeline -----------------------------------------------------------


def test_analyze_produces_a_scored_report(image, cache):
    fake = FakeGemini()
    report = analyze(image, cache=cache, client=ExtractionClient(fake))

    assert report.overall.score is not None
    assert report.overall.band == "قوی"
    assert len(report.categories) == 5
    assert report.narrative == "Three bedrooms open off the hall."
    assert report.meta.passes  # cost/latency recorded


def test_all_five_passes_run_in_order(image, cache):
    fake = FakeGemini()
    analyze(image, cache=cache, client=ExtractionClient(fake))
    used = fake.prompts_used()
    assert used[0] == prompts.PREFLIGHT
    assert used[1] == prompts.PASS_A
    assert prompts.PASS_A_REFINE in used
    assert used[-3] == prompts.PASS_B
    assert used[-2] == prompts.PASS_C
    assert used[-1] == prompts.NARRATIVE


def test_narrative_never_receives_the_image(image, cache):
    """Section 5 rule 1, enforced structurally: the narrative call is text only."""
    fake = FakeGemini()
    analyze(image, cache=cache, client=ExtractionClient(fake))
    narrative_call = next(
        c for c in fake.calls if c["system_instruction"] == prompts.NARRATIVE
    )
    blocks = narrative_call["input"]
    assert all(block["type"] == "text" for block in blocks)


def test_low_confidence_refinement_does_not_overwrite_the_full_page_read(image, cache):
    fake = FakeGemini(refine_confidence=0.1)
    report = analyze(image, cache=cache, client=ExtractionClient(fake))
    labels = {s.label_verbatim for s in report.derived.spaces}
    assert "REFINED" not in labels


def test_higher_confidence_refinement_wins(image, cache):
    fake = FakeGemini(refine_confidence=0.99)
    report = analyze(image, cache=cache, client=ExtractionClient(fake))
    labels = {s.label_verbatim for s in report.derived.spaces}
    assert labels == {"REFINED"}


def test_cache_returns_an_identical_report_for_identical_bytes(image, cache):
    first = analyze(image, cache=cache, client=ExtractionClient(FakeGemini()))
    second_client = FakeGemini()
    second = analyze(image, cache=cache, client=ExtractionClient(second_client))
    assert second.model_dump() == first.model_dump()
    assert second_client.calls == []  # nothing was re-requested


def test_a_report_cached_under_an_older_schema_is_a_miss_not_a_crash(image, cache):
    """A schema change must not make `fpa analyze` fail on an old cache entry."""
    report = analyze(image, cache=cache, client=ExtractionClient(FakeGemini()))
    stale = json.loads(cache.path(report.sha256, "report").read_text())
    del stale["derived"]["toilet_ids"]
    cache.path(report.sha256, "report").write_text(json.dumps(stale))

    fresh = FakeGemini()
    again = analyze(image, cache=cache, client=ExtractionClient(fresh))
    assert again.derived.toilet_ids == report.derived.toilet_ids
    # Extraction was still cached, so only the narrative was re-requested.
    assert fresh.prompts_used() == [prompts.NARRATIVE]


def test_no_cache_forces_fresh_calls(image, cache):
    analyze(image, cache=cache, client=ExtractionClient(FakeGemini()))
    fresh = FakeGemini()
    analyze(image, cache=cache, use_cache=False, client=ExtractionClient(fresh))
    assert fresh.calls


def test_rescore_replays_scoring_without_vision_calls(image, cache):
    report = analyze(image, cache=cache, client=ExtractionClient(FakeGemini()))
    replayed = rescore(report.sha256, cache=cache, with_narrative=False)
    assert replayed.overall.score == report.overall.score
    assert replayed.narrative is None
    assert replayed.meta.passes == []


def test_rescore_accepts_a_sha_prefix(image, cache):
    report = analyze(image, cache=cache, client=ExtractionClient(FakeGemini()))
    replayed = rescore(report.sha256[:10], cache=cache, with_narrative=False)
    assert replayed.sha256 == report.sha256


def test_rescore_without_cached_extraction_is_a_clear_error(cache):
    with pytest.raises(FileNotFoundError, match="استخراج کش‌شده‌ای"):
        rescore("deadbeef", cache=cache, with_narrative=False)


def test_profile_changes_the_cache_key(image, cache):
    analyze(image, cache=cache, client=ExtractionClient(FakeGemini()))
    profiled = FakeGemini()
    report = analyze(
        image,
        cache=cache,
        client=ExtractionClient(profiled),
        profile=Profile(cooking="daily"),
    )
    # Extraction is reused, but the profiled report is computed fresh.
    assert report.household_fit is not None
    assert any(s.name == "kitchen_and_daily_meals" for s in report.household_fit.sub_scores)


def test_non_floor_plan_is_rejected_before_extraction(image, cache):
    fake = FakeGemini(is_floor_plan=False)
    with pytest.raises(PreflightRejection) as excinfo:
        analyze(image, cache=cache, client=ExtractionClient(fake))
    assert "پلان معماری برچسب‌خورده نیست" in str(excinfo.value)
    # Only the pre-flight call was made — no full extraction spend.
    assert fake.prompts_used() == [prompts.PREFLIGHT]


def test_plan_with_no_text_is_rejected(image, cache):
    fake = FakeGemini(text_regions="none")
    with pytest.raises(PreflightRejection):
        analyze(image, cache=cache, client=ExtractionClient(fake))


def test_null_findings_are_reported(image, cache):
    report = analyze(image, cache=cache, client=ExtractionClient(FakeGemini()))
    joined = " ".join(report.null_findings)
    # The synthetic plan has no north arrow and no printed total area.
    assert "فلش شمال" in joined
    assert "متراژ کل" in joined


def test_validator_drops_hallucinated_numbers_from_the_narrative(image, cache):
    fake = FakeGemini(
        narrative_text="The plan is generous. The garage measures 987.65 square metres."
    )
    report = analyze(image, cache=cache, client=ExtractionClient(fake))
    assert "987.65" not in (report.narrative or "")
    assert report.narrative_validation["rejected_sentences"]


def test_narrative_can_be_skipped_entirely(image, cache):
    fake = FakeGemini()
    report = analyze(image, cache=cache, client=ExtractionClient(fake), with_narrative=False)
    assert report.narrative is None
    assert prompts.NARRATIVE not in fake.prompts_used()

# --- partial-cache resume ----------------------------------------------------


class _FailsOn:
    """Wraps the fake's interactions so one pass blows up like a spent quota."""

    def __init__(self, inner, prefix: str) -> None:
        self._inner = inner
        self._prefix = prefix

    def create(self, **kwargs):
        if kwargs["system_instruction"].startswith(self._prefix):
            raise RuntimeError("simulated quota exhaustion")
        return self._inner.create(**kwargs)


def test_a_failure_late_in_the_chain_keeps_what_was_already_paid_for(image, cache):
    """A fourteen-room plan is seventeen model calls; losing pass B must not
    discard the sixteen before it.

    This bit for real: a Gemini free tier ran out of per-minute quota during
    pass B and the whole run — preflight, pass A, and fourteen crop refinements
    — was thrown away, because the chain only cached after all four passes had
    returned.
    """
    fake = FakeGemini()
    fake.interactions = _FailsOn(fake.interactions, prompts.PASS_B)

    with pytest.raises(Exception):
        analyze(image, cache=cache, client=ExtractionClient(fake), with_narrative=False)

    sha = sha256_bytes(Path(image).read_bytes())
    assert cache.has(sha, "preflight"), "preflight was discarded"
    assert cache.has(sha, "pass_a"), "pass A and its crop refinements were discarded"
    assert not cache.has(sha, "pass_b")


def test_resuming_re_runs_only_the_passes_that_are_missing(image, cache):
    fake = FakeGemini()
    fake.interactions = _FailsOn(fake.interactions, prompts.PASS_C)
    with pytest.raises(Exception):
        analyze(image, cache=cache, client=ExtractionClient(fake), with_narrative=False)

    resumed = FakeGemini()
    report = analyze(
        image, cache=cache, client=ExtractionClient(resumed), with_narrative=False
    )

    used = resumed.prompts_used()
    # The expensive part: the full-page read and its fourteen crops are cached,
    # so a resume must not touch either.
    assert not any(p.startswith(prompts.PASS_A_REFINE) for p in used)
    assert not any(
        p.startswith(prompts.PASS_A) and not p.startswith(prompts.PASS_A_REFINE)
        for p in used
    )
    assert [p for p in used if p.startswith(prompts.PASS_C)], "pass C never re-ran"
    assert report.overall.score is not None


def test_refinement_can_be_switched_off_to_fit_a_daily_quota(image, cache, monkeypatch):
    """Fourteen crops is most of a run's cost, and all of a free tier's day.

    Off by request only: on a photographed plan the crop pass is the biggest
    accuracy lever there is, so the default stays on.
    """
    from floorplan_analysis import config

    monkeypatch.setattr(config, "REFINE_ENABLED", False)
    fake = FakeGemini()
    report = analyze(image, cache=cache, client=ExtractionClient(fake), with_narrative=False)

    used = fake.prompts_used()
    assert not any(p.startswith(prompts.PASS_A_REFINE) for p in used)
    # Preflight, pass A, pass B, pass C and nothing else.
    assert len(used) == 4
    assert report.overall.score is not None
