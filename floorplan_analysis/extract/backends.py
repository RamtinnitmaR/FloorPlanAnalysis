"""The two wire formats: Google's Interactions API, and /chat/completions.

Each backend takes a `providers.Request` and returns a `providers.Reply`. Every
difference between vendors — how an image block is spelled, where the token
counts live, what a refusal looks like — is absorbed here, so nothing upstream
of `ExtractionClient` knows which key served a pass.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import replace
from typing import Any

import httpx
from google import genai
from pydantic import BaseModel

from . import providers
from .providers import Provider, ProviderHTTPError, Reply, Request, Usage

# JSON Schema keywords structured outputs does not support. Left in place they
# are rejected, so they are stripped rather than silently relied upon. The
# accepted subset is wide — $ref, $defs, anyOf, enum, minimum/maximum and the
# array bounds all survive — so this list is short.
_UNSUPPORTED_KEYS = frozenset({"pattern", "multipleOf", "uniqueItems", "default"})

# Words in a 4xx body that mean "this model will not do structured outputs",
# as opposed to "this request is malformed". The distinction decides whether we
# step the JSON mode down and retry or give up on the provider. The last two
# are Groq's own phrasing when its `json_object` mode server-side-validates the
# model's completion and rejects it — a "thinking" model's raw output (reasoning
# text around the answer) commonly is not itself valid JSON, even though the
# answer embedded in it is; `prompt` mode drops that validation and leaves
# extraction to our own tolerant parser instead.
_SCHEMA_REJECTION_HINTS = (
    "response_format",
    "json_schema",
    "structured output",
    "structured_output",
    "not supported",
    "unsupported",
    "does not support",
    "failed to validate json",
    "adjust your prompt",
)

# Effort levels the OpenAI-compatible `reasoning` block accepts. Gemini's
# `minimal` has no equivalent there.
_OPENROUTER_EFFORT = {
    "minimal": "low",
    "low": "low",
    "medium": "medium",
    "high": "high",
}

# Groq's Qwen models take a `reasoning_effort` of "none" or "default" — nothing
# in between, and nothing derived from our four-level effort scale. "default"
# lets the model think as long as it wants, which on a busy plan (pass_b
# topology, a dozen rooms) can spend the whole of Groq's tight max_tokens
# ceiling on reasoning and leave no room to write the answer. So thinking is
# turned off outright rather than tuned — trading some of what "effort" is
# meant to buy for actually finishing inside the budget. Overridable per the
# same pattern as everything else provider-specific here.
_GROQ_REASONING_EFFORT_DEFAULT = "none"


# gpt-oss models on Groq take "low"/"medium"/"high" instead of "none"/"default"
# and are not handled here; only Qwen's two-value scheme is.
def _wants_groq_reasoning_control(model: str) -> bool:
    return "qwen" in model.lower()

_TIMEOUT_S = 180.0

# Some gateways reserve `max_tokens` against a per-minute token budget up
# front, rather than what a request actually goes on to produce, and reject a
# request outright rather than truncating it. That is a fixed ceiling on any
# provider's cheapest free tier, not a transient rate limit — waiting and
# resending the same request fails the same way every time. But the error
# names both numbers, so the fix is exact rather than a guess.
_OVERSIZE_HINT = re.compile(r"Limit (\d+),\s*Requested (\d+)")
_OVERSIZE_SAFETY_MARGIN = 64
_MIN_MAX_TOKENS = 256
_MAX_SEND_ATTEMPTS = 5


def gemini_schema(model: type[BaseModel]) -> dict[str, Any]:
    """Pydantic model -> a schema structured outputs will accept.

    Every object gets `additionalProperties: false` and a `required` list naming
    all of its properties, which is what makes the output shape a guarantee
    rather than a hope. Aliases are used for the wire format, so `Opening.from_`
    is asked for as `from`. OpenAI-style strict mode demands the same two
    properties, so this one transform serves both backends.
    """

    def walk(node: Any) -> Any:
        if isinstance(node, list):
            return [walk(item) for item in node]
        if not isinstance(node, dict):
            return node

        out = {k: walk(v) for k, v in node.items() if k not in _UNSUPPORTED_KEYS}
        if "properties" in out and isinstance(out["properties"], dict):
            out["additionalProperties"] = False
            out["required"] = list(out["properties"].keys())
        return out

    return walk(model.model_json_schema(by_alias=True))


# --- Gemini ------------------------------------------------------------------


class GeminiBackend:
    """Google's Interactions API. The only backend with server-enforced schemas."""

    def __init__(self, client: Any = None, provider: Provider = providers.GEMINI) -> None:
        self.provider = provider
        self._client = client if client is not None else genai.Client(
            api_key=provider.api_key()
        )

    def send(self, request: Request) -> Reply:
        body: dict[str, Any] = {
            "model": request.model,
            # The system instruction is byte-stable per pass, so implicit
            # caching picks it up across every image processed by this process.
            "system_instruction": request.system,
            "input": request.content,
            "generation_config": {
                "max_output_tokens": request.max_tokens,
                "thinking_level": request.effort,
            },
            # Nothing here is a conversation, and floor plans are not ours to
            # leave on someone else's server.
            "store": False,
        }
        if request.schema is not None:
            body["response_format"] = {
                "type": "text",
                "mime_type": "application/json",
                "schema": request.schema,
            }

        response = self._client.interactions.create(**body)

        status = getattr(response, "status", None)
        if status != "completed":
            code, message = _first_error(response)
            return Reply(
                text="",
                status="incomplete" if status == "incomplete" else "failed",
                error_code=code,
                error_message=message,
                json_mode="native",
            )

        usage = getattr(response, "usage", None)
        return Reply(
            text=getattr(response, "output_text", None) or "",
            usage=Usage(
                input_tokens=getattr(usage, "total_input_tokens", 0) or 0,
                output_tokens=getattr(usage, "total_output_tokens", 0) or 0,
                cache_read_tokens=getattr(usage, "total_cached_tokens", 0) or 0,
                thinking_tokens=getattr(usage, "total_thought_tokens", 0) or 0,
            ),
            json_mode="native",
        )


def _first_error(response: Any) -> tuple[str | None, str | None]:
    """The code and message of the first diagnostic on a non-completed run."""
    errors = getattr(response, "errors", None) or []
    if not errors:
        return None, None
    first = errors[0]
    return getattr(first, "code", None), getattr(first, "message", None)


# --- OpenAI-compatible -------------------------------------------------------


class OpenAICompatBackend:
    """`/chat/completions`, as served by OpenRouter, Groq, Ollama, LM Studio.

    Owns the JSON-mode negotiation described in `providers`: it starts at the
    provider's declared ceiling and steps down when a model rejects the request,
    remembering the outcome per model id.
    """

    def __init__(self, provider: Provider, http: Any = None) -> None:
        self.provider = provider
        # Built here rather than on first use: the crop pass sends from several
        # threads at once, and a lazy build would race.
        self._http = http if http is not None else httpx.Client(timeout=_TIMEOUT_S)
        # model id -> the mode that last worked for it.
        self._json_mode: dict[str, str] = {}

    def _headers(self) -> dict[str, str]:
        headers = {
            "Authorization": f"Bearer {self.provider.api_key() or ''}",
            "Content-Type": "application/json",
        }
        if self.provider.name == "openrouter":
            # OpenRouter attributes free-tier usage to a referring app; without
            # these the request still works, it just shows up as anonymous.
            headers["HTTP-Referer"] = "https://github.com/floorplan-analysis"
            headers["X-Title"] = "Floor Plan Analysis"
        return headers

    def send(self, request: Request) -> Reply:
        mode = self._json_mode.get(request.model, self.provider.json_mode)
        if request.schema is None:
            mode = "text"

        # Two independent things can need a retry here: the JSON mode stepping
        # down (schema -> object -> prompt) and max_tokens shrinking to fit a
        # per-minute token ceiling. Worst case is both in the same call, so the
        # budget covers more than either alone would need.
        for _ in range(_MAX_SEND_ATTEMPTS):
            payload = self._payload(request, mode)
            try:
                data = self._post(payload)
            except ProviderHTTPError as exc:
                degraded = _step_down(mode) if _is_schema_rejection(exc) else None
                if degraded is not None:
                    mode = degraded
                    continue

                overage = _oversize_reduction(exc)
                if overage is not None:
                    reduced = request.max_tokens - overage - _OVERSIZE_SAFETY_MARGIN
                    if reduced < _MIN_MAX_TOKENS:
                        raise ProviderHTTPError(
                            exc.status_code,
                            f"{exc} — even trimmed to the smallest usable "
                            f"max_tokens this still does not fit "
                            f"{self.provider.name}'s per-minute token budget; "
                            f"this model's free tier may not have room for a "
                            f"full-page vision call at all",
                            exc.body,
                        ) from exc
                    request = replace(request, max_tokens=reduced)
                    continue

                raise

            if request.schema is not None:
                self._json_mode[request.model] = mode
            return _reply_from(data, mode)

        raise ProviderHTTPError(
            400,
            f"{self.provider.name} rejected every JSON mode and token budget "
            f"tried for model {request.model!r}; set FPA_"
            f"{self.provider.name.upper()}_EXTRACTION_MODEL to a model that "
            f"supports JSON output",
        )

    def _payload(self, request: Request, mode: str) -> dict[str, Any]:
        system = request.system
        if request.schema is not None and mode in ("object", "prompt"):
            # Below strict mode the schema is only a request, so it has to be
            # in the prompt where the model will actually read it.
            system += providers.schema_instruction(request.schema)

        payload: dict[str, Any] = {
            "model": request.model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": _translate_content(request.content)},
            ],
            "max_tokens": request.max_tokens,
        }

        if request.schema is not None and mode == "schema":
            payload["response_format"] = {
                "type": "json_schema",
                "json_schema": {
                    "name": request.schema_name,
                    "strict": True,
                    "schema": request.schema,
                },
            }
        elif request.schema is not None and mode == "object":
            payload["response_format"] = {"type": "json_object"}

        if self.provider.reasoning == "openrouter":
            payload["reasoning"] = {"effort": _OPENROUTER_EFFORT[request.effort]}
        elif self.provider.reasoning == "groq" and _wants_groq_reasoning_control(
            request.model
        ):
            payload["reasoning_effort"] = os.environ.get(
                "FPA_GROQ_REASONING_EFFORT", _GROQ_REASONING_EFFORT_DEFAULT
            )

        return payload

    def _post(self, payload: dict[str, Any]) -> dict[str, Any]:
        url = f"{self.provider.base_url}/chat/completions"
        try:
            response = self._http.post(url, headers=self._headers(), json=payload)
        except httpx.TimeoutException as exc:
            # A timeout is worth another key, so it is given a retryable status
            # rather than surfacing as a transport error the retry loop ignores.
            raise ProviderHTTPError(504, f"{self.provider.name} timed out: {exc}") from exc
        except httpx.HTTPError as exc:
            raise ProviderHTTPError(503, f"{self.provider.name} unreachable: {exc}") from exc

        if response.status_code >= 400:
            message = _error_message(response.text)
            if response.status_code == 404:
                # The likeliest cause is a registry default that has since been
                # retired — free vision lineups turn over fast — not a bad
                # request, so the fix is named rather than left to a traceback.
                message += (
                    f" (registry default for {self.provider.name} may be stale; "
                    f"override with FPA_{self.provider.name.upper()}_<ROLE>_MODEL, "
                    f"see `fpa providers`)"
                )
            raise ProviderHTTPError(response.status_code, message, response.text)

        data = response.json()
        # OpenRouter reports upstream failures as a 200 carrying an error body.
        if not data.get("choices") and isinstance(data.get("error"), dict):
            error = data["error"]
            code = error.get("code")
            raise ProviderHTTPError(
                code if isinstance(code, int) else 502,
                str(error.get("message", "upstream error")),
                data,
            )
        return data


def _error_message(text: str) -> str:
    try:
        body = json.loads(text)
    except (json.JSONDecodeError, TypeError):
        return text[:400]
    error = body.get("error", body)
    if isinstance(error, dict):
        return str(error.get("message", error))[:400]
    return str(error)[:400]


def _is_schema_rejection(exc: ProviderHTTPError) -> bool:
    """A 4xx that means "not this JSON mode" rather than "not this request".

    Only 400/404/422 qualify: a 429 is quota and a 401 is the key, and stepping
    the JSON mode down would not help either.
    """
    if exc.status_code not in (400, 404, 422):
        return False
    haystack = f"{exc} {exc.body or ''}".lower()
    return any(hint in haystack for hint in _SCHEMA_REJECTION_HINTS)


def _oversize_reduction(exc: ProviderHTTPError) -> int | None:
    """How many tokens over a per-minute ceiling this request was, if that is
    what the error says.

    Groq's shape — "...tokens per minute (TPM): Limit 8000, Requested
    19158..." — names both numbers, so this is an exact fix rather than a
    guess: only `max_tokens` is ours to shrink (the image and schema are
    fixed), so the retry subtracts precisely the reported overage.
    """
    if exc.status_code not in (413, 429):
        return None
    haystack = f"{exc} {exc.body or ''}"
    if "minute" not in haystack.lower():
        return None
    match = _OVERSIZE_HINT.search(haystack)
    if not match:
        return None
    limit, requested = int(match.group(1)), int(match.group(2))
    return requested - limit if requested > limit else None


def _step_down(mode: str) -> str | None:
    order = ("schema", "object", "prompt")
    if mode not in order:
        return None
    index = order.index(mode)
    return order[index + 1] if index + 1 < len(order) else None


def _translate_content(content: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Provider-neutral blocks -> the OpenAI vision message format."""
    out: list[dict[str, Any]] = []
    for block in content:
        if block.get("type") == "image":
            mime = block.get("mime_type", "image/jpeg")
            out.append(
                {
                    "type": "image_url",
                    "image_url": {"url": f"data:{mime};base64,{block['data']}"},
                }
            )
        else:
            out.append({"type": "text", "text": block.get("text", "")})
    return out


def _reply_from(data: dict[str, Any], mode: str) -> Reply:
    choices = data.get("choices") or [{}]
    choice = choices[0]
    message = choice.get("message") or {}
    finish = choice.get("finish_reason")

    # An explicit refusal field beats guessing from the text; only some models
    # populate it.
    refusal = message.get("refusal")
    if refusal or finish == "content_filter":
        return Reply(
            text="",
            status="failed",
            error_code="content_filter",
            error_message=str(refusal or "blocked by the provider's content filter"),
            json_mode=mode,
        )
    if finish == "length":
        return Reply(text="", status="incomplete", json_mode=mode)

    usage = data.get("usage") or {}
    prompt_details = usage.get("prompt_tokens_details") or {}
    completion_details = usage.get("completion_tokens_details") or {}

    return Reply(
        text=message.get("content") or "",
        usage=Usage(
            input_tokens=usage.get("prompt_tokens", 0) or 0,
            output_tokens=usage.get("completion_tokens", 0) or 0,
            cache_read_tokens=prompt_details.get("cached_tokens", 0) or 0,
            thinking_tokens=completion_details.get("reasoning_tokens", 0) or 0,
        ),
        json_mode=mode,
    )


def build(provider: Provider, client: Any = None) -> providers.Backend:
    """The backend for one provider. `client` is only meaningful for Gemini."""
    if provider.base_url is None:
        return GeminiBackend(client, provider)
    return OpenAICompatBackend(provider)
