"""The vision layer: the only code in the project that sends an image anywhere.

Everything downstream of here is arithmetic, which is why the boundary is drawn
so hard. A pass names a *role* (`extraction`, `preflight`, `narrative`) and asks
for a schema; which vendor and which model answers it is resolved underneath.

  - `passes.py` — the chain itself: preflight, A, crop refinement, B, C.
  - `prompts.py` — one system prompt per pass, and nothing else.
  - `client.py` — the single wrapper every call goes through: structured
    outputs, rate-limit retry, failover between keys, usage capture.
  - `providers.py` — the registry of which free keys exist and what each role
    resolves to on each of them.
  - `backends.py` — the two wire formats, Google's Interactions API and
    `/chat/completions`.

Only Gemini enforces a schema server-side, so the OpenAI-compatible backend
negotiates downwards per model and parses tolerantly. That asymmetry is
contained here: a caller gets a validated pydantic model or an error, and never
has to know which of the two it came from.
"""
