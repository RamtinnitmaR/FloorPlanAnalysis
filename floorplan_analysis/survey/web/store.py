"""Drafts on disk, keyed by an unguessable id.

The canvas needs no session: the state of a survey is the draft, and every
question is derivable from it. So there is nothing to keep in memory between
requests, nothing to expire, and nothing lost when the server restarts — which
is the part the thread-driven linear wizard could never promise.
"""

from __future__ import annotations

import json
import secrets
from pathlib import Path

from ..model import SurveyDraft


class DraftStore:
    def __init__(self, root: Path | str) -> None:
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)

    def path(self, draft_id: str) -> Path:
        # Ids are generated here and never taken from a URL segment without
        # this check, so a crafted id cannot walk out of the store.
        if not draft_id.replace("-", "").replace("_", "").isalnum():
            raise ValueError("bad draft id")
        return self.root / f"{draft_id}.json"

    def create(self, draft: SurveyDraft | None = None) -> str:
        draft_id = secrets.token_urlsafe(12)
        self.save(draft_id, draft or SurveyDraft())
        return draft_id

    def load(self, draft_id: str) -> SurveyDraft | None:
        try:
            path = self.path(draft_id)
        except ValueError:
            return None
        if not path.is_file():
            return None
        return SurveyDraft.model_validate(json.loads(path.read_text()))

    def save(self, draft_id: str, draft: SurveyDraft) -> None:
        self.path(draft_id).write_text(
            json.dumps(draft.model_dump(), ensure_ascii=False, indent=2)
        )
