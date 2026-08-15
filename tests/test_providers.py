"""The multi-provider chain: resolution, failover, and the JSON negotiation.

Nothing here touches the network. The OpenAI-compatible backend is driven
through an httpx MockTransport, so the request bodies asserted on are the ones
that would actually go out.
"""

from __future__ import annotations

import json

import httpx
import pytest

from floorplan_analysis.extract import backends, providers
from floorplan_analysis.extract.backends import OpenAICompatBackend
from floorplan_analysis.extract.client import (
    ExtractionClient,
    ExtractionError,
    MissingCredentials,
    ModelRefusal,
    ensure_credentials,
)
from floorplan_analysis.extract.providers import (
    Provider,
    ProviderHTTPError,
    Reply,
    Request,
    Usage,
)
from floorplan_analysis.schemas import PassA

from .fake_client import DEFAULT_NARRATIVE, fixture_payload
from .fixtures.synthetic_plan import plan

_PASS_A = plan()[0].model_dump(by_alias=True)
_PASS_A_JSON = json.dumps(_PASS_A)


# --- Chain resolution --------------------------------------------------------


def test_chain_defaults_to_every_provider_with_a_key(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "g")
    monkeypatch.setenv("GROQ_API_KEY", "q")
    assert [p.name for p in providers.resolve_chain()] == ["gemini", "groq"]


def test_a_provider_without_a_key_is_not_in_the_default_chain(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "o")
    assert [p.name for p in providers.resolve_chain()] == ["openrouter"]


def test_no_keys_at_all_still_resolves_to_gemini_for_the_error_message():
    """So the failure names the familiar free key rather than a menu."""
    assert [p.name for p in providers.resolve_chain()] == ["gemini"]
    with pytest.raises(MissingCredentials, match="aistudio.google.com/apikey"):
        ensure_credentials()


def test_an_explicit_chain_is_honoured_in_order(monkeypatch):
    monkeypatch.setenv("FPA_PROVIDERS", "groq, gemini")
    assert [p.name for p in providers.resolve_chain()] == ["groq", "gemini"]


def test_a_pin_beats_the_chain(monkeypatch):
    """An eval run that failed over would be measuring two models at once."""
    monkeypatch.setenv("FPA_PROVIDERS", "gemini,groq")
    monkeypatch.setenv("GEMINI_API_KEY", "g")
    assert [p.name for p in providers.resolve_chain("groq")] == ["groq"]


def test_the_pin_can_come_from_the_environment(monkeypatch):
    monkeypatch.setenv("FPA_PROVIDER", "openrouter")
    assert [p.name for p in providers.resolve_chain()] == ["openrouter"]


def test_an_unknown_provider_names_the_ones_that_exist():
    with pytest.raises(providers.UnknownProvider, match="gemini, groq, openrouter"):
        providers.resolve_chain("anthropic")


def test_keyless_providers_are_dropped_from_an_explicit_chain(monkeypatch):
    monkeypatch.setenv("FPA_PROVIDERS", "gemini,groq")
    monkeypatch.setenv("GROQ_API_KEY", "q")
    client = ExtractionClient()
    assert client.providers == ["groq"]


# --- Model resolution --------------------------------------------------------


def test_each_provider_resolves_its_own_model_for_a_role():
    for provider in providers.PROVIDERS.values():
        for role in providers.ROLES:
            assert providers.model_for(provider, role)


def test_a_per_provider_env_var_overrides_the_registry(monkeypatch):
    monkeypatch.setenv("FPA_GROQ_EXTRACTION_MODEL", "some/other-vision-model")
    assert providers.model_for(providers.GROQ, "extraction") == "some/other-vision-model"
    # And does not leak into another provider.
    assert providers.model_for(providers.GEMINI, "extraction").startswith("gemini")


def test_preflight_falls_back_to_the_extraction_model():
    """Screening must not be silently downgraded to a weaker model."""
    provider = Provider(
        name="x",
        key_env=("X_KEY",),
        models={"extraction": "big-vision", "narrative": "cheap-text"},
        json_mode="object",
        signup="",
        base_url="https://example.invalid/v1",
    )
    assert providers.model_for(provider, "preflight") == "big-vision"


# --- Tolerant JSON parsing ---------------------------------------------------


@pytest.mark.parametrize(
    "raw",
    [
        '{"a": 1}',
        '```json\n{"a": 1}\n```',
        '```\n{"a": 1}\n```',
        'Here is the inventory:\n\n{"a": 1}',
        '{"a": 1}\n\nLet me know if you need anything else.',
    ],
)
def test_json_survives_the_wrapping_a_free_model_puts_around_it(raw):
    assert json.loads(providers.extract_json_object(raw)) == {"a": 1}


def test_braces_inside_a_string_do_not_end_the_object():
    raw = 'Result:\n{"label": "KITCHEN {see note}", "n": {"x": 1}}'
    parsed = json.loads(providers.extract_json_object(raw))
    assert parsed["label"] == "KITCHEN {see note}"
    assert parsed["n"] == {"x": 1}


def test_the_schema_instruction_carries_the_required_properties():
    schema = backends.gemini_schema(PassA)
    text = providers.schema_instruction(schema)
    assert "required" in text
    assert "spaces" in text


# --- The OpenAI-compatible backend -------------------------------------------


def mock_backend(provider, responses):
    """A backend whose transport replays `responses` (status, body) in order."""
    seen: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        status, body = responses[min(len(seen) - 1, len(responses) - 1)]
        return httpx.Response(status, json=body)

    http = httpx.Client(transport=httpx.MockTransport(handler))
    return OpenAICompatBackend(provider, http=http), seen


def completion(text: str, finish: str = "stop", usage: dict | None = None) -> dict:
    return {
        "choices": [{"message": {"content": text}, "finish_reason": finish}],
        "usage": usage or {},
    }


def request_for(schema_model=PassA, max_tokens=1000, model="test-model") -> Request:
    return Request(
        name="pass_a",
        system="SYSTEM",
        content=[
            {"type": "text", "text": "read this"},
            {"type": "image", "data": "QUJD", "mime_type": "image/jpeg"},
        ],
        model=model,
        effort="high",
        max_tokens=max_tokens,
        schema=backends.gemini_schema(schema_model) if schema_model else None,
    )


def tpm_error(limit: int, requested: int) -> tuple[int, dict]:
    message = (
        f"Request too large for model `test-model` in organization `org_x` "
        f"service tier `on_demand` on tokens per minute (TPM): Limit {limit}, "
        f"Requested {requested}, please reduce your message size and try again."
    )
    return 413, {"error": {"message": message}}


def test_an_image_block_becomes_a_data_uri(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "o")
    backend, seen = mock_backend(providers.OPENROUTER, [(200, completion(_PASS_A_JSON))])
    backend.send(request_for())

    content = seen[0]["messages"][1]["content"]
    assert content[0] == {"type": "text", "text": "read this"}
    assert content[1]["image_url"]["url"] == "data:image/jpeg;base64,QUJD"


def test_strict_schema_is_asked_for_first_where_the_provider_supports_it(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "o")
    backend, seen = mock_backend(providers.OPENROUTER, [(200, completion(_PASS_A_JSON))])
    reply = backend.send(request_for())

    assert seen[0]["response_format"]["type"] == "json_schema"
    assert seen[0]["response_format"]["json_schema"]["strict"] is True
    assert reply.json_mode == "schema"
    # The schema is the guarantee here, so it is not also pasted into the prompt.
    assert seen[0]["messages"][0]["content"] == "SYSTEM"


def test_groqs_own_json_validation_failure_degrades_the_json_mode(monkeypatch):
    """Groq's json_object mode validates the model's completion server-side and
    400s if it isn't valid JSON — common for a "thinking" model whose raw output
    is reasoning text wrapped around the answer. The message carries none of the
    usual "not supported" phrasing, so it needs its own recognition."""
    monkeypatch.setenv("GROQ_API_KEY", "q")
    rejection = (
        400,
        {
            "error": {
                "message": "Failed to validate JSON. Please adjust your prompt. "
                "See 'failed_generation' for more details."
            }
        },
    )
    backend, seen = mock_backend(
        providers.GROQ, [rejection, (200, completion(_PASS_A_JSON))]
    )
    reply = backend.send(request_for())

    assert reply.json_mode == "prompt"
    assert "response_format" not in seen[1]


def test_a_model_that_rejects_strict_schemas_degrades_to_json_object(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "o")
    rejection = (400, {"error": {"message": "response_format json_schema is not supported"}})
    backend, seen = mock_backend(
        providers.OPENROUTER, [rejection, (200, completion(_PASS_A_JSON))]
    )
    reply = backend.send(request_for())

    assert reply.json_mode == "object"
    assert seen[1]["response_format"] == {"type": "json_object"}
    # Below strict mode the schema has to be somewhere the model will read it.
    assert "JSON Schema" in seen[1]["messages"][0]["content"]


def test_a_model_that_rejects_json_object_too_degrades_to_the_prompt(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "o")
    rejection = (400, {"error": {"message": "response_format is not supported"}})
    backend, seen = mock_backend(
        providers.OPENROUTER, [rejection, rejection, (200, completion(_PASS_A_JSON))]
    )
    reply = backend.send(request_for())

    assert reply.json_mode == "prompt"
    assert "response_format" not in seen[2]
    assert "JSON Schema" in seen[2]["messages"][0]["content"]


def test_a_provider_that_starts_below_strict_mode_only_has_one_step_left(monkeypatch):
    """Groq's declared ceiling is json_object, so it degrades straight to prompt."""
    monkeypatch.setenv("GROQ_API_KEY", "q")
    rejection = (400, {"error": {"message": "response_format is not supported"}})
    backend, seen = mock_backend(
        providers.GROQ, [rejection, (200, completion(_PASS_A_JSON))]
    )

    assert backend.send(request_for()).json_mode == "prompt"
    assert seen[0]["response_format"] == {"type": "json_object"}
    assert "response_format" not in seen[1]


def test_the_working_json_mode_is_remembered_per_model(monkeypatch):
    """The rejected request is paid once per process, not once per pass."""
    monkeypatch.setenv("OPENROUTER_API_KEY", "o")
    rejection = (400, {"error": {"message": "json_schema not supported"}})
    backend, seen = mock_backend(
        providers.OPENROUTER, [rejection, (200, completion(_PASS_A_JSON))]
    )
    backend.send(request_for())
    backend.send(request_for())

    assert len(seen) == 3
    assert seen[2]["response_format"] == {"type": "json_object"}


def test_a_quota_error_is_not_mistaken_for_a_schema_problem(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "q")
    backend, seen = mock_backend(
        providers.GROQ, [(429, {"error": {"message": "rate limit reached"}})]
    )
    with pytest.raises(ProviderHTTPError) as excinfo:
        backend.send(request_for())

    assert excinfo.value.status_code == 429
    # Stepping the JSON mode down would not have helped, so it was not tried.
    assert len(seen) == 1


def test_a_per_minute_token_ceiling_shrinks_max_tokens_and_retries(monkeypatch):
    """Groq's error names the exact overage, so the retry is a precise fix, not
    a guess — request the amount that would have fit."""
    monkeypatch.setenv("GROQ_API_KEY", "q")
    backend, seen = mock_backend(
        providers.GROQ, [tpm_error(8000, 8500), (200, completion(_PASS_A_JSON))]
    )
    reply = backend.send(request_for(max_tokens=5000))

    assert reply.status == "completed"
    assert len(seen) == 2
    assert seen[1]["max_tokens"] == 5000 - 500 - backends._OVERSIZE_SAFETY_MARGIN


def test_a_token_ceiling_too_tight_to_fix_is_a_clear_error_not_a_retry_loop(
    monkeypatch,
):
    """Shrinking below a usable floor means the image and schema alone are over
    budget — no amount of retrying the same request fixes that."""
    monkeypatch.setenv("GROQ_API_KEY", "q")
    backend, seen = mock_backend(providers.GROQ, [tpm_error(8000, 19158)])

    with pytest.raises(ProviderHTTPError, match="does not fit"):
        backend.send(request_for(max_tokens=1000))
    assert len(seen) == 1


def test_a_plain_rate_limit_is_not_mistaken_for_an_oversize_request(monkeypatch):
    """"Rate limit reached" carries no Limit/Requested pair — retrying with a
    smaller max_tokens would not help a request-count limit, only waiting would."""
    monkeypatch.setenv("GROQ_API_KEY", "q")
    backend, seen = mock_backend(
        providers.GROQ, [(429, {"error": {"message": "rate limit reached"}})]
    )
    with pytest.raises(ProviderHTTPError):
        backend.send(request_for())
    assert len(seen) == 1


def test_usage_is_mapped_onto_the_same_fields_gemini_reports(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "q")
    usage = {
        "prompt_tokens": 900,
        "completion_tokens": 120,
        "prompt_tokens_details": {"cached_tokens": 400},
        "completion_tokens_details": {"reasoning_tokens": 60},
    }
    backend, _ = mock_backend(
        providers.GROQ, [(200, completion(_PASS_A_JSON, usage=usage))]
    )
    reply = backend.send(request_for())

    assert reply.usage.input_tokens == 900
    assert reply.usage.output_tokens == 120
    assert reply.usage.cache_read_tokens == 400
    assert reply.usage.thinking_tokens == 60


def test_a_truncated_completion_is_reported_as_incomplete(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "q")
    backend, _ = mock_backend(providers.GROQ, [(200, completion("{", finish="length"))])
    assert backend.send(request_for()).status == "incomplete"


def test_a_content_filter_is_reported_as_a_refusal(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "q")
    backend, _ = mock_backend(
        providers.GROQ, [(200, completion("", finish="content_filter"))]
    )
    reply = backend.send(request_for())
    assert reply.status == "failed"
    assert reply.error_code == "content_filter"


def test_an_upstream_error_carried_on_a_200_is_still_an_error(monkeypatch):
    """OpenRouter reports a dead upstream model this way."""
    monkeypatch.setenv("OPENROUTER_API_KEY", "o")
    backend, _ = mock_backend(
        providers.OPENROUTER,
        [(200, {"error": {"code": 503, "message": "no instances available"}})],
    )
    with pytest.raises(ProviderHTTPError) as excinfo:
        backend.send(request_for())
    assert excinfo.value.status_code == 503


def test_effort_is_only_sent_where_the_provider_accepts_it(monkeypatch):
    """An unknown parameter is a 400 on some gateways."""
    monkeypatch.setenv("OPENROUTER_API_KEY", "o")
    monkeypatch.setenv("GROQ_API_KEY", "q")
    router, router_seen = mock_backend(
        providers.OPENROUTER, [(200, completion(_PASS_A_JSON))]
    )
    groq, groq_seen = mock_backend(providers.GROQ, [(200, completion(_PASS_A_JSON))])
    router.send(request_for())
    groq.send(request_for())

    assert router_seen[0]["reasoning"] == {"effort": "high"}
    assert "reasoning" not in groq_seen[0]


def test_groqs_qwen_model_gets_thinking_turned_off(monkeypatch):
    """Left uncontrolled, Qwen's own reasoning can spend the whole of Groq's
    tight max_tokens ceiling before writing an answer — this is what actually
    truncated pass_b_topology against a real key, so it is disabled outright
    rather than mapped from our effort scale."""
    monkeypatch.setenv("GROQ_API_KEY", "q")
    backend, seen = mock_backend(providers.GROQ, [(200, completion(_PASS_A_JSON))])
    backend.send(request_for(model="qwen/qwen3.6-27b"))
    assert seen[0]["reasoning_effort"] == "none"


def test_the_reasoning_effort_override_is_honoured(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "q")
    monkeypatch.setenv("FPA_GROQ_REASONING_EFFORT", "default")
    backend, seen = mock_backend(providers.GROQ, [(200, completion(_PASS_A_JSON))])
    backend.send(request_for(model="qwen/qwen3.6-27b"))
    assert seen[0]["reasoning_effort"] == "default"


def test_a_non_qwen_groq_model_is_left_alone(monkeypatch):
    """gpt-oss models take a different value set (low/medium/high); sending
    Qwen's "none"/"default" there would be an invalid parameter, so only Qwen
    model ids get reasoning_effort at all."""
    monkeypatch.setenv("GROQ_API_KEY", "q")
    backend, seen = mock_backend(providers.GROQ, [(200, completion(_PASS_A_JSON))])
    backend.send(request_for(model="llama-3.3-70b-versatile"))
    assert "reasoning_effort" not in seen[0]


# --- Failover ----------------------------------------------------------------


class StubBackend:
    """A backend that replays a scripted list of replies or exceptions."""

    def __init__(self, provider: Provider, script: list) -> None:
        self.provider = provider
        self.script = list(script)
        self.requests: list[Request] = []
        self.calls = 0

    def send(self, request: Request):
        self.calls += 1
        self.requests.append(request)
        item = self.script[min(self.calls - 1, len(self.script) - 1)]
        if isinstance(item, Exception):
            raise item
        return item


def ok_reply(text: str = _PASS_A_JSON, mode: str = "schema") -> Reply:
    return Reply(text=text, usage=Usage(input_tokens=10), json_mode=mode)


def call_pass_a(client: ExtractionClient):
    return client.call(name="pass_a", system="SYSTEM", content=[], output_model=PassA)


def test_an_exhausted_key_moves_the_pass_to_the_next_provider(monkeypatch):
    monkeypatch.setattr("floorplan_analysis.extract.client.time.sleep", lambda _: None)
    quota = ProviderHTTPError(429, "quota exceeded")
    first = StubBackend(providers.GEMINI, [quota])
    second = StubBackend(providers.GROQ, [ok_reply()])

    result = call_pass_a(ExtractionClient(backends_=[first, second]))

    assert result.plan.level == _PASS_A["plan"]["level"]
    # Two attempts on the dead key, not four: another key is waiting.
    assert first.calls == 2
    assert second.calls == 1


def test_the_serving_provider_is_recorded_on_the_pass(monkeypatch):
    """Two runs of one plan can disagree because they landed on different models."""
    monkeypatch.setattr("floorplan_analysis.extract.client.time.sleep", lambda _: None)
    first = StubBackend(providers.GEMINI, [ProviderHTTPError(429, "quota")])
    second = StubBackend(providers.GROQ, [ok_reply()])

    client = ExtractionClient(backends_=[first, second])
    call_pass_a(client)

    assert client.passes[0].model.startswith("groq:")
    assert client.providers == ["gemini", "groq"]


def test_each_provider_is_asked_for_its_own_model(monkeypatch):
    """A pass names a role; the model behind it is the serving provider's."""
    monkeypatch.setenv("FPA_GROQ_EXTRACTION_MODEL", "groq-vision")
    monkeypatch.setattr("floorplan_analysis.extract.client.time.sleep", lambda _: None)
    first = StubBackend(providers.GEMINI, [ProviderHTTPError(500, "boom")])
    second = StubBackend(providers.GROQ, [ok_reply()])

    call_pass_a(ExtractionClient(backends_=[first, second]))

    assert first.requests[0].model.startswith("gemini")
    assert second.requests[0].model == "groq-vision"


def test_max_tokens_is_clamped_to_a_providers_lower_ceiling():
    """Groq rejects a request over its ceiling outright rather than truncating
    to it, so config.MAX_TOKENS (sized for Gemini's larger combined budget)
    must not go out unclamped."""
    backend = StubBackend(providers.GROQ, [ok_reply()])
    ExtractionClient(backends_=[backend]).call(
        name="pass_a", system="S", content=[], output_model=PassA
    )
    assert backend.requests[0].max_tokens == providers.GROQ.max_output_tokens


def test_a_provider_with_no_declared_ceiling_gets_the_full_budget():
    backend = StubBackend(providers.GEMINI, [ok_reply()])
    ExtractionClient(backends_=[backend]).call(
        name="pass_a", system="S", content=[], output_model=PassA, max_tokens=32000
    )
    assert backend.requests[0].max_tokens == 32000


def test_the_preflight_role_is_cheap_effort_on_whichever_provider_serves_it():
    backend = StubBackend(providers.GROQ, [ok_reply()])
    ExtractionClient(backends_=[backend]).call(
        name="preflight", system="S", content=[], output_model=PassA, role="preflight"
    )
    assert backend.requests[0].effort == "low"


def test_the_last_provider_s_failure_is_the_one_raised(monkeypatch):
    monkeypatch.setattr("floorplan_analysis.extract.client.time.sleep", lambda _: None)
    first = StubBackend(providers.GEMINI, [ProviderHTTPError(429, "quota")])
    second = StubBackend(providers.GROQ, [ProviderHTTPError(429, "also quota")])

    with pytest.raises(ProviderHTTPError, match="also quota"):
        call_pass_a(ExtractionClient(backends_=[first, second]))


def test_a_refusal_is_worth_trying_on_a_different_model():
    refused = Reply(text="", status="failed", error_code="safety", error_message="blocked")
    first = StubBackend(providers.GEMINI, [refused])
    second = StubBackend(providers.GROQ, [ok_reply()])

    assert call_pass_a(ExtractionClient(backends_=[first, second])) is not None


def test_a_refusal_everywhere_is_still_a_refusal():
    refused = Reply(text="", status="failed", error_code="safety", error_message="blocked")
    first = StubBackend(providers.GEMINI, [refused])
    second = StubBackend(providers.GROQ, [refused])

    with pytest.raises(ModelRefusal):
        call_pass_a(ExtractionClient(backends_=[first, second]))


def test_a_token_ceiling_on_a_tighter_provider_moves_to_the_next_one():
    """Groq's max_tokens ceiling is well under Gemini's; a truncation there is
    not evidence the next provider, with more room, would truncate too."""
    truncated = Reply(text="{", status="incomplete")
    first = StubBackend(providers.GROQ, [truncated])
    second = StubBackend(providers.GEMINI, [ok_reply()])

    assert call_pass_a(ExtractionClient(backends_=[first, second])) is not None
    assert second.calls == 1


def test_a_token_ceiling_on_the_last_provider_is_still_a_clear_error():
    truncated = Reply(text="{", status="incomplete")
    only = StubBackend(providers.GEMINI, [truncated])

    with pytest.raises(ExtractionError, match="token ceiling"):
        call_pass_a(ExtractionClient(backends_=[only]))


# --- Repairing a reply that missed the schema --------------------------------


def test_a_reply_wrapped_in_prose_is_parsed_without_a_second_call():
    backend = StubBackend(providers.GROQ, [ok_reply(f"```json\n{_PASS_A_JSON}\n```")])
    client = ExtractionClient(backends_=[backend])

    assert call_pass_a(client).plan.level == _PASS_A["plan"]["level"]
    assert backend.calls == 1


def test_a_malformed_reply_gets_one_repair_round_trip():
    backend = StubBackend(
        providers.GROQ, [ok_reply("I cannot produce that."), ok_reply()]
    )
    client = ExtractionClient(backends_=[backend])

    assert call_pass_a(client) is not None
    assert backend.calls == 2
    assert [p.name for p in client.passes] == ["pass_a", "pass_a::repair"]


def test_a_second_malformed_reply_is_a_failure_not_a_third_try():
    backend = StubBackend(providers.GROQ, [ok_reply("nope"), ok_reply("still nope")])
    client = ExtractionClient(backends_=[backend])

    with pytest.raises(ExtractionError, match="does not match its schema, twice"):
        call_pass_a(client)
    assert backend.calls == 2


def test_a_server_enforced_schema_is_not_retried():
    """Gemini promised the shape; asking again buys an identical failure."""
    backend = StubBackend(providers.GEMINI, [ok_reply("not json", mode="native")])
    client = ExtractionClient(backends_=[backend])

    with pytest.raises(ExtractionError, match="does not match its schema"):
        call_pass_a(client)
    assert backend.calls == 1


# --- The whole pipeline on a non-Gemini provider ------------------------------


def chat_completions_backend(provider: Provider, *, wrap: bool = False):
    """A backend serving the same fixtures `FakeGemini` does, over HTTP.

    `wrap` makes every reply chatty — fenced and prefaced — which is what a free
    model in `prompt` JSON mode actually tends to send back.
    """
    seen: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        seen.append(body)
        system = body["messages"][0]["content"]
        blocks = body["messages"][1]["content"]
        instruction = next(
            (b["text"] for b in blocks if b.get("type") == "text"), ""
        )
        payload = fixture_payload(system, instruction)
        text = payload if isinstance(payload, str) else json.dumps(payload)
        if wrap and not isinstance(payload, str):
            text = f"Sure — here is the JSON you asked for:\n\n```json\n{text}\n```\n"
        return httpx.Response(200, json=completion(text))

    http = httpx.Client(transport=httpx.MockTransport(handler))
    return OpenAICompatBackend(provider, http=http), seen


@pytest.fixture
def plan_image(tmp_path):
    from PIL import Image

    path = tmp_path / "plan.jpg"
    Image.new("RGB", (2400, 1800), "white").save(path, format="JPEG")
    return path


def test_the_full_pipeline_runs_on_an_openai_compatible_provider(plan_image, tmp_path):
    from floorplan_analysis.cache import Cache
    from floorplan_analysis.pipeline import analyze

    backend, seen = chat_completions_backend(providers.GROQ)
    report = analyze(
        plan_image,
        cache=Cache(tmp_path / "cache"),
        client=ExtractionClient(backends_=[backend]),
    )

    assert report.overall.score is not None
    assert report.narrative == DEFAULT_NARRATIVE
    # Preflight, A, the crops, B, C, and the narrative all went out as chat
    # completions, and every pass is attributed to the serving provider.
    assert len(seen) == len(report.meta.passes)
    assert all(p.model.startswith("groq:") for p in report.meta.passes)


def test_a_chatty_provider_still_produces_the_same_report(plan_image, tmp_path):
    """Fences and preambles are the normal output of a free model, not an error."""
    from floorplan_analysis.cache import Cache
    from floorplan_analysis.pipeline import analyze

    clean, _ = chat_completions_backend(providers.GROQ)
    chatty, _ = chat_completions_backend(providers.GROQ, wrap=True)

    baseline = analyze(
        plan_image,
        cache=Cache(tmp_path / "a"),
        client=ExtractionClient(backends_=[clean]),
    )
    wrapped = analyze(
        plan_image,
        cache=Cache(tmp_path / "b"),
        client=ExtractionClient(backends_=[chatty]),
    )

    assert wrapped.overall.score == baseline.overall.score
    assert [c.score for c in wrapped.categories] == [c.score for c in baseline.categories]


def test_the_vision_passes_carry_the_image_to_an_openai_provider(plan_image, tmp_path):
    from floorplan_analysis.cache import Cache
    from floorplan_analysis.pipeline import analyze

    backend, seen = chat_completions_backend(providers.GROQ)
    analyze(
        plan_image,
        cache=Cache(tmp_path / "cache"),
        client=ExtractionClient(backends_=[backend]),
        with_narrative=False,
    )

    def has_image(body: dict) -> bool:
        return any(
            block.get("type") == "image_url"
            for block in body["messages"][1]["content"]
        )

    assert all(has_image(body) for body in seen)


# --- The registry listing ----------------------------------------------------


def test_describe_reports_which_keys_are_present(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "q")
    rows = {row["name"]: row for row in providers.describe()}

    assert rows["groq"]["key_present"] is True
    assert rows["groq"]["in_chain"] is True
    assert rows["gemini"]["key_present"] is False
    assert rows["gemini"]["in_chain"] is False
    assert set(rows["groq"]["models"]) == set(providers.ROLES)
