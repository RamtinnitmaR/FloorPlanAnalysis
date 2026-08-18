"""The provider registry: which free keys exist, and how to talk to each one.

The pipeline needs four vision calls and a narrative call per plan, which is
more than one free tier comfortably gives you in a day. So a provider here is a
*substitutable* source of those calls: `ExtractionClient` walks a chain of them
and moves to the next key when one runs out of quota.

Two shapes of backend cover everything in the registry:

  - `GeminiBackend` speaks Google's Interactions API natively, because that is
    the only one of the three with real structured outputs — a schema the server
    enforces rather than a request the model may ignore.
  - `OpenAICompatBackend` speaks `/chat/completions`, which OpenRouter, Groq,
    and any local Ollama or LM Studio all implement.

The awkward part is JSON. Gemini guarantees the shape; the free models behind
the other two mostly do not, and which ones do changes week to week. So the
OpenAI-compatible backend negotiates downwards at runtime — strict schema, then
`json_object`, then schema-in-the-prompt — and remembers what worked per model,
so a given model pays the rejected request once per process rather than once per
pass.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from typing import Any, Protocol

from .. import config

# The three jobs a model is asked to do here. They are separated because the
# cheap one (screening) should be allowed to run on a cheaper model than the one
# carrying the report's accuracy.
ROLES = ("extraction", "preflight", "narrative")

# How much of a JSON guarantee a provider gives, best first. `native` is Gemini's
# server-side structured outputs; `schema` is OpenAI-style strict json_schema;
# `object` is "valid JSON, shape unchecked"; `prompt` is nothing but the schema
# written into the system instruction.
JSON_MODES = ("native", "schema", "object", "prompt")

# Anything at `object` or below can hand back prose around the JSON, so the
# parse has to be tolerant. See `extract_json_object`.
_FENCE = "```"


@dataclass(frozen=True)
class Provider:
    name: str
    # Every spelling of the key worth honouring, in resolution order.
    key_env: tuple[str, ...]
    models: dict[str, str]
    json_mode: str
    signup: str
    base_url: str | None = None
    # How the provider spells reasoning effort, if it accepts one at all.
    # Sending an unknown parameter is a 400 on some gateways, so the default is
    # to send nothing.
    reasoning: str | None = None
    # A provider with no vision model cannot serve the four extraction passes.
    vision: bool = True
    # The hard ceiling `max_tokens` accepts on this endpoint, if lower than
    # config.MAX_TOKENS. Gemini's 32000 is a combined thinking+output budget;
    # some OpenAI-compatible gateways reject anything over their own, smaller
    # context-derived cap outright rather than truncating to it.
    max_output_tokens: int | None = None
    notes: str = ""

    def api_key(self) -> str | None:
        for name in self.key_env:
            value = os.environ.get(name)
            if value:
                return value
        return None


# --- The registry ------------------------------------------------------------

# Free-tier model ids churn faster than this file will be edited. Every one of
# these is overridable with FPA_<PROVIDER>_<ROLE>_MODEL, and `fpa providers`
# prints what is actually resolved — treat the defaults as a starting point, not
# a promise.

GEMINI = Provider(
    name="gemini",
    key_env=("GEMINI_API_KEY", "GOOGLE_API_KEY"),
    # Sourced from config so the documented FPA_EXTRACTION_MODEL and
    # FPA_PREFLIGHT_MODEL keep working exactly as before.
    models={
        "extraction": config.EXTRACTION_MODEL,
        "preflight": config.PREFLIGHT_MODEL,
        "narrative": config.NARRATIVE_MODEL,
    },
    json_mode="native",
    signup="https://aistudio.google.com/apikey",
    reasoning="gemini",
    notes="server-enforced schemas; the only provider here with a real guarantee",
)

OPENROUTER = Provider(
    name="openrouter",
    key_env=("OPENROUTER_API_KEY",),
    base_url="https://openrouter.ai/api/v1",
    models={
        "extraction": "qwen/qwen2.5-vl-72b-instruct:free",
        "preflight": "qwen/qwen2.5-vl-72b-instruct:free",
        "narrative": "meta-llama/llama-3.3-70b-instruct:free",
    },
    json_mode="schema",
    signup="https://openrouter.ai/keys",
    reasoning="openrouter",
    notes="one key, many vendors; ':free' ids are rate-limited per day",
)

GROQ = Provider(
    name="groq",
    key_env=("GROQ_API_KEY",),
    base_url="https://api.groq.com/openai/v1",
    models={
        # Groq's vision lineup turns over fast — llama-4-scout served this role
        # until Groq retired it; qwen3.6-27b is the current replacement, and it
        # is a preview model, so it is the first one worth re-checking against
        # `console.groq.com/docs/vision` if this pass starts 404ing again.
        "extraction": "qwen/qwen3.6-27b",
        "preflight": "qwen/qwen3.6-27b",
        "narrative": "llama-3.3-70b-versatile",
    },
    # Groq takes json_object on everything but strict json_schema only on some
    # models, so starting a step down costs one round trip less than probing.
    json_mode="object",
    signup="https://console.groq.com/keys",
    reasoning="groq",
    # Groq rejects a request over this outright rather than truncating to it —
    # config.MAX_TOKENS (32000) is sized for Gemini's larger combined budget.
    max_output_tokens=16384,
    notes="fast, but the free daily token cap is the tightest of the three; vision model is preview-tier",
)

PROVIDERS: dict[str, Provider] = {p.name: p for p in (GEMINI, OPENROUTER, GROQ)}


def resolve_chain(pinned: str | None = None) -> list[Provider]:
    """The providers to try, in order.

    A pin (`--provider`, or `FPA_PROVIDER`) wins outright — an eval run that
    silently failed over to a different model would be measuring two things at
    once. Otherwise `FPA_PROVIDERS` is an explicit comma-separated chain, and
    with neither set the chain is every provider whose key is in the
    environment. Gemini is first in every default ordering because it is the
    only one that enforces the schema server-side.
    """
    pinned = pinned or os.environ.get("FPA_PROVIDER") or None
    if pinned:
        return [_lookup(pinned.strip())]

    configured = os.environ.get("FPA_PROVIDERS", "").strip()
    if configured:
        return [_lookup(name.strip()) for name in configured.split(",") if name.strip()]

    available = [p for p in PROVIDERS.values() if p.api_key()]
    # Falling back to Gemini alone keeps the no-key error message the familiar
    # one rather than a list of things the user never asked about.
    return available or [GEMINI]


def _lookup(name: str) -> Provider:
    try:
        return PROVIDERS[name.lower()]
    except KeyError:
        raise UnknownProvider(
            f"سرویس‌دهنده‌ی ناشناخته {name!r}؛ سرویس‌دهنده‌های شناخته‌شده: "
            f"{', '.join(sorted(PROVIDERS))}"
        ) from None


def model_for(provider: Provider, role: str) -> str:
    """The model id for one role on one provider.

    FPA_<PROVIDER>_<ROLE>_MODEL is the override; without it, the registry
    default. Preflight falls back to the extraction model so that nothing is
    silently screened by a weaker model than the one doing the work.
    """
    if role not in ROLES:
        raise ExtractionError(
            f"نقش ناشناخته {role!r}؛ یکی از این‌ها انتظار می‌رفت: {', '.join(ROLES)}"
        )

    override = os.environ.get(f"FPA_{provider.name.upper()}_{role.upper()}_MODEL")
    if override:
        return override
    return provider.models.get(role) or provider.models["extraction"]


def describe() -> list[dict[str, Any]]:
    """Registry state for `fpa providers`."""
    # `resolve_chain` falls back to Gemini so that a keyless run fails with a
    # familiar message. That fallback is not a usable chain, so it is not
    # reported as one here.
    chain = [p.name for p in resolve_chain() if p.api_key()]
    rows = []
    for provider in PROVIDERS.values():
        key = provider.api_key()
        rows.append(
            {
                "name": provider.name,
                "key_env": provider.key_env[0],
                "key_present": key is not None,
                "in_chain": provider.name in chain,
                "json_mode": provider.json_mode,
                "vision": provider.vision,
                "signup": provider.signup,
                "notes": provider.notes,
                "models": {role: model_for(provider, role) for role in ROLES},
            }
        )
    return rows


# --- Errors ------------------------------------------------------------------


class ExtractionError(RuntimeError):
    pass


class UnknownProvider(ExtractionError):
    pass


class ProviderHTTPError(ExtractionError):
    """A non-2xx from an OpenAI-compatible endpoint.

    Carries `status_code` under the same attribute name the Google SDK's own
    error hierarchy uses, so one retry policy can read both.
    """

    def __init__(self, status_code: int, message: str, body: Any = None) -> None:
        self.status_code = status_code
        self.body = body
        super().__init__(f"HTTP {status_code}: {message}")


def status_of(exc: Exception) -> int | None:
    """The HTTP status behind a backend error.

    The Interactions resource raises from a private error hierarchy that is not
    importable from `google.genai`, so the status is read off the instance
    rather than matched on a class. `status_code` is that hierarchy's spelling;
    `code` is the older one, kept in case a call falls through to it.
    """
    for attribute in ("status_code", "code"):
        value = getattr(exc, attribute, None)
        if isinstance(value, int):
            return value
    return None


# --- The normalised request and reply ----------------------------------------


@dataclass
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    thinking_tokens: int = 0


@dataclass
class Request:
    name: str
    system: str
    # Provider-neutral blocks, in the shape `ingest.image_block` produces:
    # {"type": "text", "text": ...} and {"type": "image", "data": <b64>,
    # "mime_type": ...}. Each backend translates.
    content: list[dict[str, Any]]
    model: str
    effort: str
    max_tokens: int
    schema: dict[str, Any] | None = None
    schema_name: str = "response"


@dataclass
class Reply:
    text: str
    # "completed" | "incomplete" | "failed", normalised across providers.
    status: str = "completed"
    error_code: str | None = None
    error_message: str | None = None
    usage: Usage = field(default_factory=Usage)
    # What the JSON actually came back under, for the cost table and for tests.
    json_mode: str = "native"


class Backend(Protocol):
    provider: Provider

    def send(self, request: Request) -> Reply: ...


# --- Tolerant JSON parsing ---------------------------------------------------


def extract_json_object(text: str) -> str:
    """The JSON object inside a reply that may be wrapped in prose or fences.

    Only needed below `native`/`schema` mode, but applied everywhere: it is a
    no-op on a reply that is already bare JSON, and the alternative is a parse
    failure that costs a whole pass.
    """
    body = text.strip()
    if body.startswith(_FENCE):
        # ```json\n{...}\n``` — drop the fence line and everything after the close.
        body = body[len(_FENCE) :]
        if "\n" in body:
            body = body.split("\n", 1)[1]
        end = body.rfind(_FENCE)
        if end != -1:
            body = body[:end]
        body = body.strip()

    if body.startswith("["):
        return body

    # A model that prefaced the JSON with "Here is the inventory:", or signed off
    # after it with "let me know if you need anything else". Scan for the first
    # balanced object rather than regexing, so nested braces survive — and do it
    # even when the text already starts with `{`, since the trailing half of a
    # chatty reply is just as fatal to the parse as the leading half.
    start = body.find("{")
    if start == -1:
        return body
    depth = 0
    in_string = False
    escaped = False
    for index in range(start, len(body)):
        char = body[index]
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
            continue
        if char == '"':
            in_string = True
        elif char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return body[start : index + 1]
    return body[start:]


def schema_instruction(schema: dict[str, Any]) -> str:
    """The system-prompt half of a degraded JSON mode.

    Appended to the pass's own system instruction rather than replacing it, so
    the prompt a provider with real structured outputs sees stays byte-identical
    to what it saw before this file existed.
    """
    return (
        "\n\nReturn a single JSON object and nothing else — no prose, no code "
        "fences, no explanation. It must validate against this JSON Schema, "
        "including every property listed as required:\n"
        f"{json.dumps(schema, separators=(',', ':'))}"
    )
