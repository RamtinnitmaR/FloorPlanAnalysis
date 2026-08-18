"""Persian text for the renderer: joining, direction, and a font to draw it with.

This Pillow is built without libraqm, so its text engine does no shaping and no
bidi — it draws codepoints left to right in their isolated forms, which turns
«اتاق خواب» into a row of disconnected letters running the wrong way. Anything
drawn that way would be misread by the vision pass, which is the exact failure
the generator spec warns about, so the text is reshaped and reordered here
before it ever reaches `ImageDraw`.

    shape("اتاق خواب")  ->  a visually-ordered string of presentation forms

**The output of `shape` is for drawing only.** It is Arabic Presentation
Forms-B in visual order, so it no longer compares equal to the original, does
not sort sensibly, and must never be written into a report, a draft, or
anything a person or a model reads as text. Everywhere else in the codebase
keeps the logical string.

Both dependencies are optional: `pip install 'floorplan-analysis[render]'`.
Nothing else in the survey path needs them, and scoring a draft must keep
working on a machine that has neither.
"""

from __future__ import annotations

import sys
from functools import lru_cache
from pathlib import Path

from PIL import ImageFont

INSTALL_HINT = "pip install 'floorplan-analysis[render]'"


class ShapingUnavailable(RuntimeError):
    """The reshaping dependencies are not installed."""


class FontUnavailable(RuntimeError):
    """No font on this machine can draw Persian."""


# --- fonts -------------------------------------------------------------------

# Tried in order; the first that exists wins. Vazirmatn is first because it is
# the one a Persian user is most likely to have installed deliberately and it
# renders Persian better than the Arabic-first system faces. The rest are what
# each platform ships, so a machine with no Persian font at all is the only case
# that fails — and it fails with instructions rather than with mojibake.
FONT_CANDIDATES: tuple[str, ...] = (
    # Vazirmatn, wherever a user may have put it
    "~/Library/Fonts/Vazirmatn-Regular.ttf",
    "/Library/Fonts/Vazirmatn-Regular.ttf",
    "/usr/share/fonts/truetype/vazirmatn/Vazirmatn-Regular.ttf",
    "/usr/local/share/fonts/Vazirmatn-Regular.ttf",
    # macOS
    "/System/Library/Fonts/GeezaPro.ttc",
    "/System/Library/Fonts/Supplemental/Arial Unicode.ttf",
    # Linux
    "/usr/share/fonts/truetype/noto/NotoSansArabic-Regular.ttf",
    "/usr/share/fonts/noto/NotoSansArabic-Regular.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    # Windows
    "C:/Windows/Fonts/tahoma.ttf",
    "C:/Windows/Fonts/arial.ttf",
)

# Letters that separate a Persian font from an Arabic-only one. A face missing
# these would draw «گچپژ» as blanks, which is worse than failing outright
# because it looks like it worked.
_PERSIAN_PROBE = "پچژگکی۰۹٫"


def _usable(path: Path) -> bool:
    """Whether this font file can actually draw Persian, not just load."""
    try:
        font = ImageFont.truetype(str(path), 24)
    except Exception:  # noqa: BLE001 - a broken font is just a candidate that lost
        return False
    return all(font.getmask(ch).getbbox() for ch in _PERSIAN_PROBE)


@lru_cache(maxsize=1)
def font_path() -> Path:
    """The first candidate on this machine that can draw Persian."""
    tried: list[str] = []
    for candidate in FONT_CANDIDATES:
        path = Path(candidate).expanduser()
        tried.append(str(path))
        if path.exists() and _usable(path):
            return path
    raise FontUnavailable(
        "فونتی که بتواند فارسی بکشد روی این سیستم پیدا نشد.\n"
        "فونت Vazirmatn را نصب کنید (https://github.com/rastikerdar/vazirmatn) "
        "یا آن را در ~/Library/Fonts/Vazirmatn-Regular.ttf بگذارید.\n"
        "مسیرهای امتحان‌شده:\n  " + "\n  ".join(tried)
    )


@lru_cache(maxsize=64)
def load_font(size_px: int) -> ImageFont.FreeTypeFont:
    """A font at this pixel size. Cached, since the renderer asks repeatedly."""
    return ImageFont.truetype(str(font_path()), size_px)


# --- shaping -----------------------------------------------------------------


@lru_cache(maxsize=1)
def _reshaper():
    try:
        import arabic_reshaper
    except ImportError as exc:  # pragma: no cover - exercised by the no-deps test
        raise ShapingUnavailable(
            f"کتابخانه‌ی arabic-reshaper نصب نیست.\n{INSTALL_HINT}"
        ) from exc
    # `delete_harakat=False` keeps any diacritics a user typed into a label;
    # dropping them would silently alter text we were asked to reproduce.
    # Ligatures stay on because lam-alef (لا) is mandatory in Arabic script —
    # without it the pair renders as two separate letters and reads as a
    # misspelling.
    return arabic_reshaper.ArabicReshaper(
        configuration={"delete_harakat": False, "support_ligatures": True}
    )


def _bidi(text: str) -> str:
    """Logical order to visual order.

    Isolated behind one function on purpose: `python-bidi` is LGPL, and if that
    ever becomes inconvenient this is the only call site to replace.
    """
    try:
        from bidi import get_display
    except ImportError:
        try:
            from bidi.algorithm import get_display  # python-bidi < 0.5
        except ImportError as exc:  # pragma: no cover
            raise ShapingUnavailable(
                f"کتابخانه‌ی python-bidi نصب نیست.\n{INSTALL_HINT}"
            ) from exc
    return get_display(text)


def shape(text: str) -> str:
    """Persian text ready to hand to `ImageDraw.text`. Never for anything else."""
    if not text:
        return text
    return _bidi(_reshaper().reshape(text))


def available() -> bool:
    """Whether rendering is possible at all on this machine."""
    try:
        shape("آ")
        font_path()
    except (ShapingUnavailable, FontUnavailable):
        return False
    return True


def requirements_error() -> str | None:
    """The reason rendering is unavailable, in Persian, or None when it is fine."""
    try:
        shape("آ")
        font_path()
    except (ShapingUnavailable, FontUnavailable) as exc:
        return str(exc)
    return None


# --- measurement helpers -----------------------------------------------------


def text_size(text: str, size_px: int) -> tuple[int, int]:
    """Rendered width and height of already-shaped text."""
    font = load_font(size_px)
    left, top, right, bottom = font.getbbox(text)
    return right - left, bottom - top


def fit_size(text: str, max_width_px: int, ideal_px: int, minimum_px: int) -> int:
    """Largest size at or below `ideal_px` that fits, but never below `minimum_px`.

    The floor is deliberate: a label that overflows its room is legible, and a
    label shrunk to eight pixels to fit is not. Legibility is what the whole
    render exists for.
    """
    for size in range(ideal_px, minimum_px - 1, -1):
        if text_size(text, size)[0] <= max_width_px:
            return size
    return minimum_px
