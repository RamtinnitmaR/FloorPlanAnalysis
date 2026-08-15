"""End-to-end pipeline and client behaviour, driven by a fake model client."""

from __future__ import annotations

import json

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
    with pytest.raises(ExtractionError, match="token ceiling"):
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
    with pytest.raises(ExtractionError, match="valid levels are"):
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
    assert report.overall.band == "Strong"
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
    with pytest.raises(FileNotFoundError, match="no cached extraction"):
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
    assert "not a labelled floor plan" in str(excinfo.value)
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
    assert "north arrow" in joined
    assert "total floor area" in joined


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
