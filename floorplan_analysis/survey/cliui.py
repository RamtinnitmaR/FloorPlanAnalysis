"""A terminal implementation of `session.Frontend`.

Deliberately plain: numbered choices, Enter to skip. Anything fancier (arrow
keys, live redraw) would need a curses layer that the web frontend cannot share,
and the flow is the part worth sharing.

Persian digits are used for the choice numbers, but the input is accepted in
either script — someone typing on a Latin keypad should not have to care.
"""

from __future__ import annotations

import sys

from .. import fa
from .script import Choice

SKIP_HINT = "Enter = رد کردن"


def _out(text: str = "") -> None:
    print(text, file=sys.stdout)


class TerminalUI:
    """Blocking, line-based. One question at a time."""

    def __init__(self, stream=None) -> None:
        self._in = stream or sys.stdin

    # --- primitives ----------------------------------------------------------

    def _read(self) -> str:
        line = self._in.readline()
        if not line:  # EOF: treat as a skip rather than crashing mid-survey
            return ""
        return line.strip()

    def _prompt(self, question: str, suffix: str = "") -> str:
        _out()
        _out(question)
        if suffix:
            _out(f"  ({suffix})")
        _out("> ")
        return self._read()

    # --- Frontend ------------------------------------------------------------

    def choose(
        self, question: str, choices: tuple[Choice, ...], *, skip: str | None = None
    ) -> str | None:
        _out()
        _out(question)
        for i, choice in enumerate(choices, start=1):
            _out(f"  {fa.to_fa_digits(str(i))}) {choice.label}")
            if choice.hint:
                _out(f"       {choice.hint}")
        if skip:
            _out(f"  ({skip})")

        while True:
            _out("> ")
            answer = fa.to_latin_digits(self._read())
            if not answer:
                return None
            if answer.isdigit() and 1 <= int(answer) <= len(choices):
                return choices[int(answer) - 1].value
            _out(f"عددی بین ۱ تا {fa.num(len(choices))} وارد کنید، یا Enter برای رد کردن.")

    def choose_many(self, question: str, choices: tuple[Choice, ...]) -> list[str]:
        _out()
        _out(question)
        for i, choice in enumerate(choices, start=1):
            _out(f"  {fa.to_fa_digits(str(i))}) {choice.label}")
        _out("  (شماره‌ها را با فاصله یا کاما جدا کنید)")
        _out("> ")

        raw = fa.to_latin_digits(self._read()).replace(",", " ").replace("،", " ")
        picked: list[str] = []
        for token in raw.split():
            if token.isdigit() and 1 <= int(token) <= len(choices):
                value = choices[int(token) - 1].value
                if value not in picked:
                    picked.append(value)
        return picked

    def confirm(self, question: str, *, default: bool | None = None) -> bool | None:
        hint = {True: "بله/خیر، Enter = بله", False: "بله/خیر، Enter = خیر", None: "بله/خیر"}[
            default
        ]
        while True:
            answer = self._prompt(question, hint).lower()
            if not answer:
                return default
            if answer in {"y", "yes", "بله", "اره", "آره", "ب"}:
                return True
            if answer in {"n", "no", "خیر", "نه", "خ"}:
                return False
            _out("«بله» یا «خیر».")

    def number(
        self,
        question: str,
        *,
        minimum: float = 0.0,
        maximum: float | None = None,
        skip: bool = True,
    ) -> float | None:
        bounds = f"{fa.num(minimum)} تا {fa.num(maximum)}" if maximum else f"از {fa.num(minimum)}"
        hint = f"{bounds}" + (f"، {SKIP_HINT}" if skip else "")
        while True:
            raw = fa.to_latin_digits(self._prompt(question, hint)).replace("٫", ".")
            if not raw:
                if skip:
                    return None
                _out("این یکی را باید جواب بدهید.")
                continue
            try:
                value = float(raw)
            except ValueError:
                _out("یک عدد وارد کنید.")
                continue
            if value < minimum or (maximum is not None and value > maximum):
                _out(f"عدد باید {bounds} باشد.")
                continue
            return value

    def text(self, question: str, *, skip: bool = True) -> str | None:
        answer = self._prompt(question, SKIP_HINT if skip else "")
        return answer or None

    def say(self, message: str, *, kind: str = "info") -> None:
        prefix = {
            "info": "",
            "ok": "✓ ",
            "warning": "⚠ ",
            "heading": "\n— ",
        }.get(kind, "")
        _out()
        _out(f"{prefix}{message}")
