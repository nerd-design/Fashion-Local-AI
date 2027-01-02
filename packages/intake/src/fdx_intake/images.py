"""Reference-image preparation: type check, EXIF strip, resize, sha256."""

from __future__ import annotations

import hashlib
import io
from dataclasses import dataclass
from pathlib import Path

from fdx_schema import ImageRole
from PIL import Image, ImageOps, UnidentifiedImageError

from .errors import IntakeError

MAX_FILE_BYTES = 20 * 1024 * 1024
MAX_EDGE_PX = 1568  # long edge the API uses without downscaling
ALLOWED_FORMATS = {"JPEG", "PNG", "WEBP"}


@dataclass(frozen=True)
class PreparedImage:
    path: Path
    role: ImageRole
    sha256: str  # of the original file
    pixels_sha256: str  # of the decoded pixels; stable across platforms
    data: bytes  # re-encoded JPEG, no metadata
    size: tuple[int, int]
    media_type: str = "image/jpeg"

    def rgb(self) -> Image.Image:
        return Image.open(io.BytesIO(self.data)).convert("RGB")


def prepare_image(path: Path, role: ImageRole) -> PreparedImage:
    try:
        raw = path.read_bytes()
    except OSError as e:
        raise IntakeError(f"image {path}: cannot read ({e.strerror})") from e
    if len(raw) > MAX_FILE_BYTES:
        raise IntakeError(f"image {path}: larger than {MAX_FILE_BYTES // 2**20} MB")
    try:
        with Image.open(io.BytesIO(raw)) as img:
            fmt = img.format
            if fmt not in ALLOWED_FORMATS:
                raise IntakeError(f"image {path}: {fmt or 'unknown'} format; use JPEG, PNG or WebP")
            img.load()
            img = ImageOps.exif_transpose(img)
            if img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info):
                rgba = img.convert("RGBA")
                flat = Image.new("RGB", rgba.size, (255, 255, 255))
                flat.paste(rgba, mask=rgba.getchannel("A"))
                img = flat
            else:
                img = img.convert("RGB")
            # Pixels, not file bytes: PNG compression differs between zlib builds.
            pixels = hashlib.sha256(f"{img.size}".encode() + img.tobytes()).hexdigest()
            img.thumbnail((MAX_EDGE_PX, MAX_EDGE_PX), Image.Resampling.LANCZOS)
            out = io.BytesIO()
            img.save(out, format="JPEG", quality=90)
            size = img.size
    except (UnidentifiedImageError, Image.DecompressionBombError, OSError) as e:
        raise IntakeError(f"image {path}: not a readable image ({e})") from e
    return PreparedImage(
        path=path,
        role=role,
        sha256=hashlib.sha256(raw).hexdigest(),
        pixels_sha256=pixels,
        data=out.getvalue(),
        size=size,
    )
