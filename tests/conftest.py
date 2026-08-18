"""Suite-wide isolation from the developer's own environment.

The provider chain is resolved from environment variables, so a machine with a
GROQ_API_KEY exported would otherwise run a different code path than CI and
quietly change what the credential tests are asserting about.

One test needs the opposite: the round-trip check in `test_survey_roundtrip.py`
exists precisely to call a real model. It carries `@pytest.mark.live_provider`
and keeps whatever the environment gave it. Note that a module-level `skipif`
cannot substitute for the marker — those are evaluated at collection time, before
fixtures run, so a test can pass its own skip guard and then have the key pulled
out from under it.
"""

from __future__ import annotations

import pytest

from floorplan_analysis.extract import providers

_CHAIN_VARS = ("FPA_PROVIDER", "FPA_PROVIDERS")


@pytest.fixture(autouse=True)
def no_ambient_provider_config(request, monkeypatch):
    if request.node.get_closest_marker("live_provider"):
        return
    for provider in providers.PROVIDERS.values():
        for name in provider.key_env:
            monkeypatch.delenv(name, raising=False)
    for name in _CHAIN_VARS:
        monkeypatch.delenv(name, raising=False)
