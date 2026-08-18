"""Image ingest: cache key, preconditions, working-size normalisation, crops.

The preconditions run before any model call. Rejecting a 900px scan here costs
nothing; discovering it after four vision passes costs real money.
"""

from __future__ import annotations

import base64
import hashlib
import io
from dataclasses import dataclass
from pathlib import Path

from PIL import Image

from . import config
from .schemas import BBox, ImageMeta, IngestFinding


class IngestRejection(Exception):
    """Raised when a precondition says not to spend tokens on this image."""

    def __init__(self, findings: list[IngestFinding]) -> None:
        self.findings = findings
        rejections = [f.message for f in findings if f.severity == "reject"]
        super().__init__("; ".join(rejections) or "image rejected at ingest")


@dataclass(slots=True)
class Ingested:
    sha256: str
    meta: ImageMeta
    findings: list[IngestFinding]
    image: Image.Image  # working copy, already resized

    @property
    def warnings(self) -> list[IngestFinding]:
        return [f for f in self.findings if f.severity == "warn"]


def sha256_bytes(data: bytes) -> str:
    """Cache key. Same bytes -> same key -> same cached report."""
    return hashlib.sha256(data).hexdigest()


def _load(path: Path) -> tuple[bytes, Image.Image]:
    raw = path.read_bytes()
    try:
        img = Image.open(io.BytesIO(raw))
        img.load()
    except Exception as exc:  # noqa: BLE001 - surfaced as a structured rejection
        raise IngestRejection(
            [
                IngestFinding(
                    code="unreadable_image",
                    severity="reject",
                    message=f"تصویر قابل خواندن نبود: {exc}",
                )
            ]
        ) from exc
    return raw, img.convert("RGB")


def check_preconditions(width: int, height: int) -> list[IngestFinding]:
    """Spec section 0. Returns findings; the caller decides whether to stop."""
    findings: list[IngestFinding] = []
    long_edge = max(width, height)
    short_edge = max(1, min(width, height))
    aspect = long_edge / short_edge

    if long_edge < config.MIN_LONG_EDGE_PX:
        findings.append(
            IngestFinding(
                code="resolution_too_low",
                severity="reject",
                message=(
                    f"کیفیت تصویر برای خواندن برچسب‌ها پایین است "
                    f"(ضلع بزرگ {long_edge} پیکسل، حداقل {config.MIN_LONG_EDGE_PX} پیکسل)"
                ),
            )
        )
    elif long_edge < config.WARN_LONG_EDGE_PX:
        findings.append(
            IngestFinding(
                code="resolution_marginal",
                severity="warn",
                message=(
                    f"با ضلع بزرگ {long_edge} پیکسل ممکن است متن ابعاد خوانده نشود؛ "
                    f"ابعاد جاافتاده را نشانه‌ی ناخوانایی بدانید، نه نبودِ ابعاد"
                ),
            )
        )

    if aspect > config.MAX_ASPECT_RATIO:
        findings.append(
            IngestFinding(
                code="aspect_ratio_extreme",
                severity="warn",
                message=(
                    f"نسبت ابعاد {aspect:.1f}:۱ نشان می‌دهد چند طبقه در یک برگه‌اند؛ "
                    f"برای خواندن مطمئن، تصویر را به یک طبقه برش بزنید"
                ),
            )
        )

    return findings


def _resize_to_working(img: Image.Image) -> Image.Image:
    """Cap the long edge at the working ceiling.

    Room bboxes come back normalised 0-1, so the crop step needs no scale
    correction at any size; the cap is about tokens and legibility. Images
    already smaller are left alone; upscaling adds no information.
    """
    long_edge = max(img.size)
    if long_edge <= config.MAX_LONG_EDGE_PX:
        return img
    scale = config.MAX_LONG_EDGE_PX / long_edge
    return img.resize(
        (max(1, round(img.width * scale)), max(1, round(img.height * scale))),
        Image.LANCZOS,
    )


def ingest(path: str | Path) -> Ingested:
    """Load, hash, check, and normalise. Raises IngestRejection on a hard stop."""
    path = Path(path)
    raw, img = _load(path)
    digest = sha256_bytes(raw)

    findings = check_preconditions(img.width, img.height)
    if any(f.severity == "reject" for f in findings):
        raise IngestRejection(findings)

    working = _resize_to_working(img)
    meta = ImageMeta(
        sha256=digest,
        original_width=img.width,
        original_height=img.height,
        working_width=working.width,
        working_height=working.height,
        long_edge_px=max(img.size),
        aspect_ratio=round(max(img.size) / max(1, min(img.size)), 3),
    )
    return Ingested(sha256=digest, meta=meta, findings=findings, image=working)


def crop_region(
    img: Image.Image,
    bbox: BBox,
    scale: float = config.CROP_SCALE,
    pad: float = config.CROP_PAD_FRACTION,
) -> Image.Image | None:
    """Crop a normalised bbox and upscale it.

    Returns None for a degenerate box rather than raising, because a bad bbox on
    one room should not abort the refinement of the other twelve.
    """
    if bbox.is_degenerate():
        return None

    box = bbox.padded(pad)
    left = int(box.x0 * img.width)
    top = int(box.y0 * img.height)
    right = int(box.x1 * img.width)
    bottom = int(box.y1 * img.height)
    if right - left < 8 or bottom - top < 8:
        return None

    crop = img.crop((left, top, right, bottom))
    target_long = min(config.MAX_LONG_EDGE_PX, int(max(crop.size) * scale))
    if target_long > max(crop.size):
        factor = target_long / max(crop.size)
        crop = crop.resize(
            (max(1, round(crop.width * factor)), max(1, round(crop.height * factor))),
            Image.LANCZOS,
        )
    return crop


def encode_jpeg(img: Image.Image, quality: int = 92) -> str:
    """Base64 JPEG for an inline image content block."""
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=quality, optimize=True)
    return base64.standard_b64encode(buf.getvalue()).decode("ascii")


def image_block(img: Image.Image) -> dict:
    return {
        "type": "image",
        "data": encode_jpeg(img),
        "mime_type": "image/jpeg",
    }
