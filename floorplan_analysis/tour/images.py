"""One upload to a clean full-sphere JPEG at several sizes.

The viewer understands exactly one thing: a 2:1 equirectangular image. Agents
have three, so the difference is dealt with once, here:

  - a **360° camera** (Insta360, Theta) gives a full 2:1 sphere;
  - a **photo-sphere app** gives a piece of one, and says which piece in GPano
    metadata;
  - a **phone's ordinary panorama mode** gives a sweep: a cylinder of unknown
    width, not a sphere at all. Every phone has it, so it has to work.

Everything is re-encoded rather than copied. Phones write the GPS position of
the home into the file, and a tour is a public page.
"""

from __future__ import annotations

import hashlib
import io
import math
import re
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageOps

from .model import PICTURE_WIDTH

MAX_BYTES = 80 * 1024 * 1024
# 16384 × 8192, the largest any consumer camera writes. Checked against the
# header before a pixel is decoded.
MAX_PIXELS = 16384 * 8192
MIN_WIDTH = 2000

# The small one is on screen while the large one is still coming.
WIDTHS = (1024, 4096, 8192)
THUMB = (320, 200)
QUALITY = {1024: 70, 4096: 82, 8192: 80}

# The vertical field of a phone held upright, which is how a sweep is taken.
# With the image's proportions this is enough to estimate how far the agent
# turned — a full turn comes out about five times as wide as it is tall.
SWEEP_VFOV_DEG = 65.0

BACKGROUND = (24, 26, 31)


class BadPanorama(ValueError):
    """A picture that cannot be used, with a reason the agent can act on."""


@dataclass(frozen=True, slots=True)
class Panorama:
    key: str
    sizes: list[int]
    hfov: float
    pitch_min: float
    pitch_max: float
    sweep: bool
    # Compass bearing of the middle of the image, if the camera recorded one.
    compass: float | None


def _gpano(image: Image.Image) -> dict[str, float]:
    raw = image.info.get("xmp") or b""
    if isinstance(raw, str):
        raw = raw.encode()
    pairs = re.findall(rb'GPano:(\w+)\s*(?:=\s*"|>)\s*([-\d.]+)', raw)
    out = {}
    for name, value in pairs:
        try:
            out[name.decode()] = float(value)
        except ValueError:
            continue
    return out


def _open(data: bytes) -> Image.Image:
    if len(data) > MAX_BYTES:
        raise BadPanorama("حجم عکس بیش از ۸۰ مگابایت است.")
    try:
        # Opening reads the header only, so the size check below comes first.
        image = Image.open(io.BytesIO(data), formats=("JPEG", "PNG", "WEBP"))
    except Image.DecompressionBombError as error:
        raise BadPanorama("ابعاد این عکس بیش از حد بزرگ است.") from error
    except Exception as error:  # noqa: BLE001 - Pillow raises a wide variety
        raise BadPanorama(
            "این فایل عکسِ JPEG، PNG یا WebP نیست. عکس HEIC آیفون را اول به JPEG "
            "تبدیل کنید."
        ) from error
    if image.width * image.height > MAX_PIXELS:
        raise BadPanorama("ابعاد این عکس بیش از حد بزرگ است.")
    return image


def _from_sphere_piece(image: Image.Image, meta: dict[str, float]):
    """Set a cropped photo-sphere where it belongs on the full one."""
    full_w = meta["FullPanoWidthPixels"]
    full_h = meta.get("FullPanoHeightPixels") or full_w / 2
    crop_w = meta.get("CroppedAreaImageWidthPixels") or image.width
    crop_h = meta.get("CroppedAreaImageHeightPixels") or image.height
    left = meta.get("CroppedAreaLeftPixels", (full_w - crop_w) / 2)
    top = meta.get("CroppedAreaTopPixels", (full_h - crop_h) / 2)
    # The last one also keeps a made-up height from asking for terabytes.
    if not (0 < crop_w <= full_w and 0 < crop_h <= full_h
            and 0 <= left <= full_w - crop_w + 1 and 0 <= top <= full_h - crop_h + 1
            and abs(2 * full_h / full_w - 1) < 0.05):
        raise BadPanorama("اطلاعات ۳۶۰ درجه‌ی داخل این عکس با ابعادش نمی‌خواند.")

    width = min(max(WIDTHS), round(image.width * full_w / crop_w))
    scale = width / full_w
    height = width // 2
    hfov = 360.0 * crop_w / full_w
    # Centred rather than left where the file had it, so that yaw 0 is the
    # middle of what was photographed. The compass moves by the same amount.
    shift = (left + crop_w / 2) / full_w * 360.0 - 180.0
    sphere = Image.new("RGB", (width, height), BACKGROUND)
    piece = image.convert("RGB").resize(
        (max(1, round(crop_w * scale)), max(1, round(crop_h * scale))), Image.LANCZOS
    )
    sphere.paste(piece, ((width - piece.width) // 2, round(top * scale)))
    return (
        sphere, hfov,
        90.0 - 180.0 * (top + crop_h) / full_h, 90.0 - 180.0 * top / full_h,
        shift,
    )


def _unstitched(image: Image.Image) -> bool:
    """Is this the camera's own file, two round pictures side by side?

    It is also twice as wide as it is tall, so its shape does not give it away.
    What does is black outside the circles, in the places where a real sphere has
    ceiling and floor, right beside picture inside them.
    """
    small = image.convert("L").resize((200, 100), Image.BOX)

    def light(x: int, y: int) -> float:
        box = (max(0, x - 3), max(0, y - 2), min(200, x + 3), min(100, y + 2))
        values = small.crop(box).tobytes()
        return sum(values) / len(values)

    outside = [light(x, y) for x in (3, 100, 197) for y in (3, 97)]
    inside = [light(x, y) for x in (50, 150) for y in (10, 50, 90)]
    return max(outside) < 14 and sum(v > 22 for v in inside) >= 4


def estimate_sweep(width: int, height: int) -> float:
    """How many degrees a phone sweep of these proportions turned through."""
    radians = 2 * math.tan(math.radians(SWEEP_VFOV_DEG / 2)) * width / height
    return min(360.0, math.degrees(radians))


def _from_sweep(image: Image.Image, hfov: float):
    """A cylinder to a sphere: columns stay put, rows are respaced by a tangent."""
    width = min(4096, round(image.width * 360.0 / hfov))
    height = width // 2
    span = round(width * hfov / 360.0)
    # Pixels per unit of tangent. On a cylinder the radius in pixels is the
    # width divided by the angle it subtends.
    radius = image.width / math.radians(hfov)
    reach = math.degrees(math.atan(image.height / 2 / radius))

    def source_row(row: int) -> float:
        pitch = math.radians(90.0 - 180.0 * row / height)
        return image.height / 2 - radius * math.tan(pitch)

    top = math.ceil(height * (90.0 - reach) / 180.0)
    bottom = math.floor(height * (90.0 + reach) / 180.0)
    mesh = []
    for row in range(bottom - top):
        y0, y1 = source_row(top + row), source_row(top + row + 1)
        mesh.append((
            (0, row, span, row + 1),
            (0, y0, 0, y1, image.width, y1, image.width, y0),
        ))
    band = image.convert("RGB").transform(
        (span, bottom - top), Image.Transform.MESH, mesh, Image.Resampling.BICUBIC
    )
    sphere = Image.new("RGB", (width, height), BACKGROUND)
    sphere.paste(band, ((width - span) // 2, top))
    return sphere, hfov, -reach, reach


def _thumbnail(sphere: Image.Image, yaw: float = 0.0) -> Image.Image:
    """The part around the horizon, which at this size passes for a photograph."""
    w, h = sphere.size
    crop_h = h * 0.36
    crop_w = crop_h * THUMB[0] / THUMB[1]
    centre = (yaw / 360.0 + 0.5) % 1.0 * w
    # Rolled first: a view across the image's edge is still one view.
    rolled = Image.new("RGB", (math.ceil(crop_w), h))
    left = centre - crop_w / 2
    for offset in (-w, 0, w):
        rolled.paste(sphere, (round(offset - left), 0))
    y = h * 0.52
    return rolled.crop(
        (0, round(y - crop_h / 2), rolled.width, round(y + crop_h / 2))
    ).resize(THUMB, Image.LANCZOS)


def _write(image: Image.Image, path: Path, quality: int) -> None:
    # No exif=, no xmp=: Pillow then writes neither, which is the point. A comment
    # it does carry over unless told otherwise, and cameras put things in those.
    image.save(path, "JPEG", quality=quality, optimize=True, progressive=True, comment=b"")


def ingest(data: bytes, folder: Path, *, sweep_hfov: float | None = None) -> Panorama:
    """Check one upload and write its sizes into `folder`.

    `sweep_hfov` overrides the estimate for a phone sweep, for the agent who
    knows they turned exactly once round.
    """
    opened = _open(data)
    meta = _gpano(opened)
    try:
        image = ImageOps.exif_transpose(opened)
        image.load()
    except Exception as error:  # noqa: BLE001 - truncated files surface here
        raise BadPanorama("این عکس ناقص است؛ دوباره بفرستید.") from error

    ratio = image.width / image.height
    compass = meta.get("PoseHeadingDegrees")
    sweep = False
    if meta.get("FullPanoWidthPixels"):
        sphere, hfov, low, high, shift = _from_sphere_piece(image, meta)
        if compass is not None:
            compass += shift
    elif 1.95 <= ratio <= 2.05 and _unstitched(image):
        raise BadPanorama(
            "این فایل خام دوربین است (دو دایره کنار هم). در اپ خود دوربین از آن خروجی "
            "عکس ۳۶۰ بگیرید و همان را بفرستید."
        )
    elif 1.95 <= ratio <= 2.05:
        sphere, hfov, low, high = image.convert("RGB"), 360.0, -90.0, 90.0
    elif ratio > 2.05:
        sweep = True
        hfov = min(360.0, max(60.0, sweep_hfov or estimate_sweep(*image.size)))
        sphere, hfov, low, high = _from_sweep(image, hfov)
    else:
        raise BadPanorama(
            "این یک عکس معمولی است، نه ۳۶۰ درجه. با دوربین ۳۶۰ یا حالت «پانوراما»ی "
            "گوشی عکس بگیرید."
        )
    if image.width < MIN_WIDTH:
        raise BadPanorama(
            "این عکس کوچک‌تر از آن است که در تمام‌صفحه واضح باشد؛ عرضش باید دست‌کم "
            "۲۰۰۰ پیکسل باشد."
        )

    salt = f"{hfov:.1f}".encode() if sweep else b""
    key = hashlib.sha256(data + salt).hexdigest()[:20]
    folder.mkdir(parents=True, exist_ok=True)
    sizes = []
    for width in WIDTHS:
        # A little enlargement is allowed so that a 3840 camera still produces a
        # 4096, which is the size every phone can hold as one texture.
        if width > max(sphere.width * 1.1, WIDTHS[0]):
            continue
        scaled = sphere if sphere.size == (width, width // 2) else sphere.resize(
            (width, width // 2), Image.LANCZOS
        )
        _write(scaled, folder / f"{key}-{width}.jpg", QUALITY[width])
        sizes.append(width)
    if sizes[-1] < min(sphere.width, 4096):
        _write(sphere.resize((sphere.width, sphere.width // 2)),
               folder / f"{key}-{sphere.width}.jpg", 82)
        sizes.append(sphere.width)
    _write(_thumbnail(sphere), folder / f"{key}-thumb.jpg", 78)
    if sweep:
        # Kept, without its metadata, so the angle can be corrected later.
        _write(image.convert("RGB"), folder / f"{key}-source.jpg", 90)
    return Panorama(
        key=key, sizes=sizes, hfov=hfov, pitch_min=low, pitch_max=high,
        sweep=sweep, compass=compass,
    )


def ingest_picture(data: bytes, folder: Path) -> tuple[str, int, int]:
    """An ordinary photograph: turned upright, made web-sized, metadata dropped."""
    opened = _open(data)
    try:
        image = ImageOps.exif_transpose(opened).convert("RGB")
    except Exception as error:  # noqa: BLE001 - truncated files surface here
        raise BadPanorama("این عکس ناقص است؛ دوباره بفرستید.") from error
    key = hashlib.sha256(b"picture:" + data).hexdigest()[:20]
    folder.mkdir(parents=True, exist_ok=True)
    image.thumbnail((PICTURE_WIDTH, PICTURE_WIDTH), Image.LANCZOS)
    _write(image, folder / f"{key}-{PICTURE_WIDTH}.jpg", 82)
    _write(ImageOps.fit(image, THUMB, Image.LANCZOS), folder / f"{key}-thumb.jpg", 78)
    return key, image.width, image.height


def rethumb(folder: Path, key: str, yaw: float) -> None:
    """Redo the thumbnail so it shows what the photograph opens on."""
    with Image.open(folder / f"{key}-{WIDTHS[0]}.jpg") as small:
        _write(_thumbnail(small.convert("RGB"), yaw), folder / f"{key}-thumb.jpg", 78)
