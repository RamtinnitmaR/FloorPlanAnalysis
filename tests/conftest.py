"""Suite-wide isolation from the developer's own environment.

The provider chain is resolved from environment variables, so a machine with a
GROQ_API_KEY exported would otherwise run a different code path than CI and
quietly change what the credential tests are asserting about.
"""

from __future__ import annotations

import pytest

from floorplan_analysis.extract import providers

_CHAIN_VARS = ("FPA_PROVIDER", "FPA_PROVIDERS")


@pytest.fixture(autouse=True)
def no_ambient_provider_config(monkeypatch):
    for provider in providers.PROVIDERS.values():
        for name in provider.key_env:
            monkeypatch.delenv(name, raising=False)
    for name in _CHAIN_VARS:
        monkeypatch.delenv(name, raising=False)
