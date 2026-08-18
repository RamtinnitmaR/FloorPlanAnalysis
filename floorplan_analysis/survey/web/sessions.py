"""Driving the blocking walk-through from a request/response world.

`session.run` asks a question and waits for the answer, which is exactly right
for a terminal and impossible for HTTP: a browser cannot hold a function call
open between two page loads. Something has to bridge the two, and there were
three ways to do it.

Rewriting the flow as a state machine — "given this draft, what is the next
question" — is the one that scales, and it is also the one that throws away the
reason `session.py` was written against a protocol in the first place. The
branching in that file is the product: which question follows which, when the
master bedroom becomes unskippable, when pacing triggers a calibration. Having a
second copy of it that answers to a different caller is how the two versions
start to disagree.

So instead the walk-through runs where it always did — top to bottom, blocking —
on its own thread, and this module hands it answers through a pair of queues.
`session.py` does not know the difference and did not change to allow it.

The cost is honest and worth stating: a thread per active visit, and state that
lives in memory. Both are fine at the scale this serves (one person walking one
flat), and neither is fine at a scale where surveys are queued by the thousand.
The draft is written to disk after every answer, so the recoverable artefact
never depends on the thread surviving — a lost session resumes from the file
through the same `--resume` path the CLI uses.
"""

from __future__ import annotations

import json
import secrets
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from queue import Empty, Queue
from typing import Any

from ..model import SurveyDraft
from ..script import Choice
from ..session import run as run_walkthrough

# How long a page load waits for the walk-through thread to produce the next
# question. Generous, because the thread only ever has to run a few lines of
# Python between one answer and the next question — if it takes longer than this
# something is wrong, and a hung page is worse than an error.
PROMPT_TIMEOUT_S = 10.0

# A visit older than this is dropped from memory. The draft file survives, so
# what is lost is the thread's position in the flow, not the answers.
SESSION_TTL_S = 6 * 60 * 60


@dataclass(slots=True)
class Prompt:
    """One question, in a form a template can render without knowing the flow."""

    kind: str  # choose | choose_many | confirm | number | text
    question: str
    choices: tuple[Choice, ...] = ()
    minimum: float | None = None
    maximum: float | None = None
    skippable: bool = True
    default: bool | None = None
    # `say()` output that arrived since the last question. Attached here rather
    # than shown on its own page, so a warning lands next to the question it is
    # about.
    notices: list[tuple[str, str]] = field(default_factory=list)


class WebFrontend:
    """A `session.Frontend` whose answers arrive from HTTP handlers."""

    def __init__(self) -> None:
        # Both bounded at one: the flow is strictly one question at a time, and a
        # queue that could buffer two would be hiding a bug rather than helping.
        self._questions: Queue[Prompt | None] = Queue(maxsize=1)
        self._answers: Queue[Any] = Queue(maxsize=1)
        self._notices: list[tuple[str, str]] = []

    # --- called on the walk-through thread ----------------------------------

    def _ask(self, prompt: Prompt) -> Any:
        prompt.notices = self._notices
        self._notices = []
        self._questions.put(prompt)
        return self._answers.get()

    def choose(self, question, choices, *, skip=None):
        return self._ask(Prompt("choose", question, tuple(choices)))

    def choose_many(self, question, choices):
        return self._ask(Prompt("choose_many", question, tuple(choices))) or []

    def confirm(self, question, *, default=None):
        return self._ask(Prompt("confirm", question, default=default))

    def number(self, question, *, minimum=0.0, maximum=None, skip=True):
        return self._ask(
            Prompt("number", question, minimum=minimum, maximum=maximum, skippable=skip)
        )

    def text(self, question, *, skip=True):
        return self._ask(Prompt("text", question, skippable=skip))

    def say(self, message, *, kind="info"):
        self._notices.append((kind, message))

    def finish(self) -> None:
        """Signal that no further question is coming."""
        self._questions.put(None)

    # --- called on the request thread ---------------------------------------

    def next_prompt(self) -> Prompt | None:
        return self._questions.get(timeout=PROMPT_TIMEOUT_S)

    def answer(self, value: Any) -> None:
        self._answers.put(value)


@dataclass
class Visit:
    """One person, one flat, one walk-through in progress."""

    id: str
    path: Path
    frontend: WebFrontend
    draft: SurveyDraft | None = None
    pending: Prompt | None = None
    finished: bool = False
    started_at: float = field(default_factory=time.monotonic)
    error: str | None = None

    def save(self) -> None:
        if self.draft is None:
            return
        self.path.write_text(
            json.dumps(self.draft.model_dump(), ensure_ascii=False, indent=2)
        )

    def current(self) -> Prompt | None:
        """The question waiting to be answered, or None when the visit is over.

        Cached, so reloading the page does not consume the next question — a
        refresh should show the same thing, not skip one.
        """
        if self.pending is not None or self.finished:
            return self.pending
        try:
            prompt = self.frontend.next_prompt()
        except Empty:
            self.error = "برداشت پاسخ نداد. صفحه را دوباره باز کنید."
            self.finished = True
            return None
        if prompt is None:
            self.finished = True
            return None
        self.pending = prompt
        return prompt

    def answer(self, value: Any) -> None:
        self.pending = None
        self.frontend.answer(value)
        # Written before the next question is even asked, so an abandoned visit
        # still leaves everything answered so far on disk.
        self.save()


class VisitStore:
    """In-memory registry of live walk-throughs, keyed by an unguessable id."""

    def __init__(self, root: Path) -> None:
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self._visits: dict[str, Visit] = {}
        self._lock = threading.Lock()

    def start(self, resume: SurveyDraft | None = None) -> Visit:
        visit_id = secrets.token_urlsafe(12)
        frontend = WebFrontend()
        visit = Visit(
            id=visit_id, path=self.root / f"{visit_id}.json", frontend=frontend
        )

        def capture(draft: SurveyDraft) -> None:
            visit.draft = draft
            visit.save()

        def walk() -> None:
            try:
                run_walkthrough(frontend, resume, on_draft=capture)
            except Exception as exc:  # noqa: BLE001 - surfaced on the page
                visit.error = f"برداشت با خطا متوقف شد: {exc}"
            finally:
                visit.save()
                frontend.finish()

        if resume is not None:
            visit.draft = resume

        thread = threading.Thread(target=walk, name=f"survey-{visit_id}", daemon=True)
        thread.start()

        with self._lock:
            self._evict_locked()
            self._visits[visit_id] = visit
        return visit

    def get(self, visit_id: str) -> Visit | None:
        with self._lock:
            return self._visits.get(visit_id)

    def _evict_locked(self) -> None:
        cutoff = time.monotonic() - SESSION_TTL_S
        for stale in [v for v in self._visits.values() if v.started_at < cutoff]:
            self._visits.pop(stale.id, None)


# --- turning form input back into what the flow expects ----------------------


def parse_answer(prompt: Prompt, form: dict[str, Any]) -> Any:
    """One submitted form to the value `session.py` is blocking on.

    The flow's contract is that a skipped question is None, and every branch in
    `session.py` is written around that — so an empty field has to arrive as
    None rather than as "" or 0.
    """
    raw = form.get("answer")

    if prompt.kind == "choose":
        return raw or None

    if prompt.kind == "choose_many":
        values = form.get("answers") or []
        return list(values) if isinstance(values, list) else [values]

    if prompt.kind == "confirm":
        if raw in (None, ""):
            return prompt.default
        return raw == "yes"

    if prompt.kind == "number":
        from ... import fa

        if not raw:
            return None
        try:
            return float(fa.to_latin_digits(str(raw)).replace("٫", "."))
        except ValueError:
            return None

    return (str(raw).strip() or None) if raw is not None else None
