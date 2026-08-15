"""sha256-keyed artifact store.

This is what makes "same bytes -> same report" true. Model calls are not
deterministic, so a cache *miss* on the same image can produce a different
report; the cache is therefore load-bearing for the reproducibility promise
rather than an optimisation on top of it. The eval harness measures the residual
variation across deliberate cache misses.

Artifacts are written per pass as they complete, so a failure in pass C does not
discard the inventory and topology already paid for.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, TypeVar

from pydantic import BaseModel

from . import config

T = TypeVar("T", bound=BaseModel)


class Cache:
    def __init__(self, root: Path | str | None = None) -> None:
        self.root = Path(root) if root is not None else config.CACHE_DIR

    def dir_for(self, sha: str) -> Path:
        return self.root / sha

    def path(self, sha: str, name: str) -> Path:
        return self.dir_for(sha) / f"{name}.json"

    def has(self, sha: str, name: str) -> bool:
        return self.path(sha, name).is_file()

    def load(self, sha: str, name: str) -> Any | None:
        target = self.path(sha, name)
        if not target.is_file():
            return None
        try:
            return json.loads(target.read_text())
        except json.JSONDecodeError:
            # A truncated artifact from an interrupted run is a miss, not a crash.
            return None

    def load_model(self, sha: str, name: str, model: type[T]) -> T | None:
        raw = self.load(sha, name)
        if raw is None:
            return None
        try:
            return model.model_validate(raw)
        except Exception:  # noqa: BLE001 - a stale schema is a miss
            return None

    def save(self, sha: str, name: str, payload: Any) -> Path:
        target = self.path(sha, name)
        target.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(payload, BaseModel):
            payload = payload.model_dump(by_alias=True)
        target.write_text(json.dumps(payload, indent=2, sort_keys=True, default=str))
        return target

    def list_shas(self) -> list[str]:
        if not self.root.is_dir():
            return []
        return sorted(p.name for p in self.root.iterdir() if p.is_dir())

    def resolve(self, prefix: str) -> str | None:
        """Allow a short sha prefix on the command line."""
        matches = [s for s in self.list_shas() if s.startswith(prefix)]
        return matches[0] if len(matches) == 1 else None
