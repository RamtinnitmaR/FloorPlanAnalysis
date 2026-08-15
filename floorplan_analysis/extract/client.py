"""Single wrapper around the model providers. Every pass goes through this.

Responsibilities kept here so no pass has to think about them:
  - turn a pydantic model into a structured-outputs JSON schema
  - resolve a pass's *role* to whichever model the serving provider uses
  - check the reply status before touching content (a refusal is HTTP 200)
  - back off and retry when a free tier's rate limit bites, then fail over to
    the next key in the chain when it is genuinely exhausted
  - capture usage and latency per call, for the section 6 cost/latency metrics

The chain is the reason this file is not just a thin adapter. One free tier does
not cover four vision passes plus a crop per room plus a narrative, so a run is
expected to cross keys, and every pass has to be able to land on a different
provider than the one before it without anything upstream noticing.
"""

from __future__ import annotations

import json
import random
import re
import threading
import time
from typing import Any, TypeVar

from pydantic import BaseModel, ValidationError

from .. import config
from ..schemas import PassMeta
from . import backends, providers
from .backends import gemini_schema  # noqa: F401 - re-exported; tests import it here
from .providers import (
    ExtractionError,
    Provider,
    Request,
    UnknownProvider,  # noqa: F401 - re-exported for callers catching it
    status_of,
)

T = TypeVar("T", bound=BaseModel)

# HTTP codes worth retrying. 429 is a free tier's requests-per-minute limit and
# is expected, not exceptional. The SDK retries these too, but with sub-2s
# backoff over four attempts, which is not on the timescale a per-minute quota
# resets on.
_RETRY_CODES = frozenset({429, 500, 502, 503, 504})
_MAX_ATTEMPTS = 4
# With another key waiting, spending 90s of backoff on this one is wasted time —
# so a chain retries less per provider and moves on sooner.
_CHAINED_ATTEMPTS = 2
_BASE_BACKOFF_S = 5.0
_MAX_BACKOFF_S = 90.0

# Words in a failed run's diagnostic that mean the model declined rather than
# the request being malformed. There is no dedicated refusal field to read.
_REFUSAL_HINTS = ("safety", "blocked", "prohibited", "recitation", "policy", "filter")


class MissingCredentials(ExtractionError):
    pass


class ModelRefusal(ExtractionError):
    def __init__(self, category: str | None, explanation: str | None) -> None:
        self.category = category
        self.explanation = explanation
        super().__init__(
            f"model declined the request (category={category}): {explanation}"
        )


def ensure_credentials(chain: list[Provider] | None = None) -> None:
    """Fail with a usable message rather than an SDK error deep in a request.

    A chain needs one working key, not all of them: the keyless providers are
    dropped by `_usable`, and this only fires when nothing is left.
    """
    chain = chain if chain is not None else providers.resolve_chain()
    if any(provider.api_key() for provider in chain):
        return

    # The chain may be one pinned provider, but the useful thing to print is
    # every free tier on offer — the reader is short a key, not short an opinion
    # about which one.
    listed = list(chain) + [p for p in providers.PROVIDERS.values() if p not in chain]
    lines = "\n".join(f"  {p.name:<11} {p.key_env[0]:<20} {p.signup}" for p in listed)
    raise MissingCredentials(
        "no model credentials found. Set any one of these — all three have a "
        f"free tier:\n{lines}\n"
        "Set several and the pipeline chains them, moving to the next key when "
        "one runs out of quota; FPA_PROVIDERS=gemini,groq fixes the order and "
        "`fpa providers` shows what is resolved.\n"
        "Everything downstream of extraction still works without a key: "
        "`fpa rescore <sha> --no-narrative` re-scores from cached extraction, "
        "and `fpa parse-dim` needs no credentials at all."
    )


def _usable(chain: list[Provider]) -> list[Provider]:
    """The providers in a chain that could actually serve a request."""
    return [provider for provider in chain if provider.api_key()]


def _retry_delay_s(exc: Exception, attempt: int) -> float:
    """Honour a server-supplied RetryInfo, else exponential backoff with jitter."""
    body = getattr(exc, "body", None)
    if body:
        # {"error": {"details": [{"@type": ".../RetryInfo", "retryDelay": "27s"}]}}
        text = body if isinstance(body, str) else json.dumps(body)
        match = re.search(r'"retry[_-]?[dD]elay":\s*"?([0-9.]+)s?"?', text)
        if match:
            return min(_MAX_BACKOFF_S, float(match.group(1)) + random.uniform(0, 1))

    backoff = _BASE_BACKOFF_S * (2**attempt)
    return min(_MAX_BACKOFF_S, backoff + random.uniform(0, backoff / 2))


def _looks_like_a_refusal(category: str | None, explanation: str | None) -> bool:
    """A failed run that a different image — or a different model — would survive.

    The APIs do not flag refusals with a dedicated field, so this reads the
    diagnostic text. Getting it wrong only changes which exception type the
    caller sees, not whether the run stops.
    """
    haystack = f"{category or ''} {explanation or ''}".lower()
    return any(hint in haystack for hint in _REFUSAL_HINTS)


class ExtractionClient:
    def __init__(
        self,
        client: Any = None,
        *,
        provider: str | None = None,
        backends_: list[providers.Backend] | None = None,
    ) -> None:
        """
        `client` is a pre-built Google client — the injection point tests and
        embedders use, and it pins the chain to Gemini alone. `provider` pins
        the chain to one registered provider by name; without either, the chain
        is whatever `providers.resolve_chain` works out from the environment.
        `backends_` skips resolution entirely and is only useful to tests.
        """
        if backends_ is not None:
            self._backends: list[providers.Backend] = list(backends_)
            self._chain = [backend.provider for backend in self._backends]
        elif client is not None:
            self._chain = [providers.GEMINI]
            self._backends = [backends.GeminiBackend(client)]
        else:
            resolved = providers.resolve_chain(provider)
            ensure_credentials(resolved)
            self._chain = _usable(resolved)
            self._backends = [backends.build(p) for p in self._chain]

        self.passes: list[PassMeta] = []
        # The crop refinement pass fans out across threads.
        self._lock = threading.Lock()

    @property
    def providers(self) -> list[str]:
        return [provider.name for provider in self._chain]

    @property
    def total_latency_s(self) -> float:
        return round(sum(p.latency_s for p in self.passes), 3)

    def _send(self, backend: providers.Backend, request: Request, attempts: int) -> Any:
        """One request to one provider, retried through its rate limit.

        `Exception` is caught rather than a named SDK error because the error
        classes the Interactions resource raises are private; anything that is
        not a retryable status is re-raised untouched on the first attempt.
        """
        for attempt in range(attempts):
            try:
                return backend.send(request)
            except Exception as exc:  # noqa: BLE001 - re-raised unless retryable
                last = attempt == attempts - 1
                if status_of(exc) not in _RETRY_CODES or last:
                    raise
                time.sleep(_retry_delay_s(exc, attempt))
        raise AssertionError("unreachable")  # pragma: no cover

    def _request(
        self,
        *,
        name: str,
        system: str,
        content: list[dict[str, Any]],
        role: str,
        model: str | None,
        effort: str | None,
        max_tokens: int,
        output_model: type[BaseModel] | None,
    ) -> tuple[str, str]:
        """Walk the chain until a provider answers. Returns (text, json_mode)."""
        effort = effort or config.ROLE_EFFORT[role]
        if effort not in config.EFFORT_LEVELS:
            raise ExtractionError(
                f"pass {name!r} asked for effort {effort!r}; valid levels are "
                f"{', '.join(sorted(config.EFFORT_LEVELS))}"
            )

        schema = gemini_schema(output_model) if output_model is not None else None
        attempts = _MAX_ATTEMPTS if len(self._backends) == 1 else _CHAINED_ATTEMPTS

        for index, backend in enumerate(self._backends):
            provider = backend.provider
            last = index == len(self._backends) - 1
            # config.MAX_TOKENS is sized for Gemini's combined thinking+output
            # budget; a tighter provider ceiling is a hard rejection there, not
            # a truncation, so it is clamped before the request goes out rather
            # than surfacing as an error the retry/failover loop can't use.
            ceiling = provider.max_output_tokens
            request = Request(
                name=name,
                system=system,
                content=content,
                # A pinned model is the caller's business and is sent as-is;
                # otherwise the role decides, per provider.
                model=model or providers.model_for(provider, role),
                effort=effort,
                max_tokens=min(max_tokens, ceiling) if ceiling else max_tokens,
                schema=schema,
                schema_name=output_model.__name__ if output_model else "response",
            )

            started = time.monotonic()
            try:
                reply = self._send(backend, request, attempts)
            except Exception:  # noqa: BLE001 - the next key may work
                if last:
                    raise
                continue
            latency = time.monotonic() - started

            # Check the status before reading content: a refusal is a 200 with
            # no output text on it.
            if reply.status == "incomplete":
                # A provider with a lower token ceiling than config.MAX_TOKENS
                # (request.max_tokens, clamped above) can truncate where the
                # next one in the chain, with more room, would not — so this is
                # worth a different key rather than an immediate failure.
                error = ExtractionError(
                    f"pass {name!r} hit the {request.max_tokens}-token ceiling "
                    f"on {provider.name} before finishing; raise config.MAX_TOKENS "
                    f"or lower the effort level"
                )
                if last:
                    raise error
                continue
            if reply.status != "completed":
                refusal = _looks_like_a_refusal(reply.error_code, reply.error_message)
                error: Exception = (
                    ModelRefusal(reply.error_code, reply.error_message)
                    if refusal
                    else ExtractionError(
                        f"pass {name!r} ended with status {reply.status!r} on "
                        f"{provider.name}"
                        + (f": {reply.error_message}" if reply.error_message else "")
                    )
                )
                if last:
                    raise error
                continue

            if not reply.text:
                error = ExtractionError(
                    f"pass {name!r} returned no text output from {provider.name}"
                )
                if last:
                    raise error
                continue

            meta = PassMeta(
                name=name,
                # Which key served this pass is the thing you want to know when
                # two runs of the same plan disagree.
                model=f"{provider.name}:{request.model}",
                latency_s=round(latency, 3),
                input_tokens=reply.usage.input_tokens,
                output_tokens=reply.usage.output_tokens,
                cache_read_tokens=reply.usage.cache_read_tokens,
                thinking_tokens=reply.usage.thinking_tokens,
            )
            with self._lock:
                self.passes.append(meta)
            return reply.text, reply.json_mode

        # Only reachable with an empty backend list, which `ensure_credentials`
        # rules out for every chain the environment can produce.
        raise ExtractionError(f"pass {name!r} had no provider to run on")

    def call(
        self,
        *,
        name: str,
        system: str,
        content: list[dict[str, Any]],
        output_model: type[T],
        role: str = "extraction",
        model: str | None = None,
        effort: str | None = None,
        max_tokens: int = config.MAX_TOKENS,
    ) -> T:
        """A pass that must return data matching `output_model`.

        Only Gemini enforces the schema server-side. Everywhere else it is a
        strong request, so the reply is parsed tolerantly and one repair round
        trip is allowed before the pass is called a failure.
        """
        text, json_mode = self._request(
            name=name,
            system=system,
            content=content,
            role=role,
            model=model,
            effort=effort,
            max_tokens=max_tokens,
            output_model=output_model,
        )
        try:
            return _parse(text, output_model)
        except (json.JSONDecodeError, ValidationError) as exc:
            if json_mode == "native":
                # The server promised this shape. A second attempt would only
                # buy a second identical failure.
                raise ExtractionError(
                    f"pass {name!r} returned output that does not match its "
                    f"schema: {exc}"
                ) from exc

            repaired, _ = self._request(
                name=f"{name}::repair",
                system=system,
                content=content + [{"type": "text", "text": _repair_note(text, exc)}],
                role=role,
                model=model,
                effort=effort,
                max_tokens=max_tokens,
                output_model=output_model,
            )
            try:
                return _parse(repaired, output_model)
            except (json.JSONDecodeError, ValidationError) as retry_exc:
                raise ExtractionError(
                    f"pass {name!r} returned output that does not match its "
                    f"schema, twice: {retry_exc}"
                ) from retry_exc

    def call_text(
        self,
        *,
        name: str,
        system: str,
        content: list[dict[str, Any]],
        role: str = "narrative",
        model: str | None = None,
        effort: str | None = None,
        max_tokens: int = config.MAX_TOKENS,
    ) -> str:
        """A pass whose output is prose. Used only by the narrative generator."""
        text, _ = self._request(
            name=name,
            system=system,
            content=content,
            role=role,
            model=model,
            effort=effort,
            max_tokens=max_tokens,
            output_model=None,
        )
        return text


def _parse(text: str, output_model: type[T]) -> T:
    return output_model.model_validate(json.loads(providers.extract_json_object(text)))


def _repair_note(text: str, exc: Exception) -> str:
    """What to tell a model that returned the wrong shape.

    Its own output goes back with the note: without it the model is being asked
    to fix something it cannot see, and tends to return the same thing again.
    """
    return (
        "Your previous reply could not be used. It must be a single JSON object "
        "matching the schema in the system instruction, with every required "
        "property present and no commentary around it.\n\n"
        f"The error was: {exc}\n\n"
        f"Your previous reply was:\n{text[:2000]}"
    )
