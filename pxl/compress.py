from __future__ import annotations

import datetime
import hashlib
import tempfile
from collections import Counter
from pathlib import Path
from typing import Any

import pillow_heif
from PIL import ExifTags, Image, ImageOps

from pxl import state

pillow_heif.register_heif_opener()

SUPPORTED_EXTENSIONS: frozenset[str] = frozenset(
    {
        ".jpg",
        ".jpeg",
        ".png",
        ".heic",
        ".heif",
        ".webp",
        ".tiff",
        ".tif",
        ".bmp",
    }
)

_EXIF_DATE_ORIGINAL = 36867
_EXIF_DATE_DIGITIZED = 36868
_EXIF_DATE_TIME = 306
_MIN_VALID_YEAR = 1990

_FORMAT_LABELS: dict[str, str] = {
    ".jpg": "JPG",
    ".jpeg": "JPG",
    ".png": "PNG",
    ".heic": "HEIC",
    ".heif": "HEIF",
    ".webp": "WebP",
    ".tiff": "TIFF",
    ".tif": "TIFF",
    ".bmp": "BMP",
}


def find_images(dir_path: Path) -> list[Path]:
    """Return sorted top-level supported image files in `dir_path`."""
    return [
        entry
        for entry in sorted(dir_path.iterdir())
        if entry.is_file() and entry.suffix.lower() in SUPPORTED_EXTENSIONS
    ]


def summarize_formats(paths: list[Path]) -> dict[str, int]:
    """Count images grouped by human-friendly format label."""
    counts: Counter[str] = Counter()
    for path in paths:
        label = _FORMAT_LABELS.get(path.suffix.lower(), path.suffix.lstrip(".").upper())
        counts[label] += 1
    return dict(counts.most_common())


def compute_file_hash(path: Path) -> str:
    """Compute SHA-256 hex digest of a local file."""
    hasher = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(65536):
            hasher.update(chunk)
    return hasher.hexdigest()


def _parse_exif_datetime(raw: Any) -> datetime.datetime | None:
    if not isinstance(raw, str):
        return None
    raw = raw.strip().rstrip("\x00")
    for fmt in ("%Y:%m:%d %H:%M:%S", "%Y-%m-%d %H:%M:%S", "%Y:%m:%d"):
        try:
            parsed = datetime.datetime.strptime(raw, fmt)
            if parsed.year >= _MIN_VALID_YEAR:
                return parsed
        except ValueError:
            continue
    return None


def extract_image_date(path: Path) -> datetime.datetime | None:
    """Extract EXIF capture date from a single image file, if present."""
    try:
        with Image.open(path) as img:
            exif = img.getexif()
            if not exif:
                return None

            exif_ifd = exif.get_ifd(ExifTags.IFD.Exif)
            for raw in (
                exif_ifd.get(_EXIF_DATE_ORIGINAL),
                exif_ifd.get(_EXIF_DATE_DIGITIZED),
                exif.get(_EXIF_DATE_ORIGINAL),
                exif.get(_EXIF_DATE_TIME),
            ):
                parsed = _parse_exif_datetime(raw)
                if parsed is not None:
                    return parsed
    except Exception:  # noqa: BLE001
        return None
    return None


def extract_capture_date(paths: list[Path]) -> datetime.datetime | None:
    """Return the median EXIF capture date across `paths`, or None if unavailable."""
    dates: list[datetime.datetime] = []
    for path in paths:
        dt = extract_image_date(path)
        if dt is not None:
            dates.append(dt)

    if not dates:
        return None

    dates.sort()
    return dates[len(dates) // 2]


def _to_rgb(image: Image.Image) -> Image.Image:
    """Convert any Pillow image mode to RGB, compositing alpha onto white."""
    has_alpha = image.mode in ("RGBA", "LA") or (
        image.mode == "P" and "transparency" in image.info
    )
    if has_alpha:
        rgba = image.convert("RGBA")
        background = Image.new("RGB", rgba.size, (255, 255, 255))
        background.paste(rgba, mask=rgba.getchannel("A"))
        return background
    if image.mode != "RGB":
        return image.convert("RGB")
    return image


def _save_jpeg(
    image: Image.Image,
    output_path: Path,
    *,
    quality: int,
    icc_profile: bytes | None,
) -> None:
    save_kwargs: dict[str, Any] = {
        "format": "JPEG",
        "quality": quality,
        "optimize": True,
        "progressive": True,
    }
    if icc_profile:
        save_kwargs["icc_profile"] = icc_profile
    image.save(output_path, **save_kwargs)


def compress_image(
    local_filename: Path, dest_dir: Path | None = None
) -> dict[state.Size, Path]:
    """
    Convert an image (JPEG, PNG, HEIC/HEIF, WebP, TIFF, BMP) to EXIF-stripped,
    correctly oriented JPEG variants in `dest_dir`.
    Returns a mapping from `state.Size` to output `Path`s.
    """
    sizes_to_generate = [state.Size.thumbnail_w_400, state.Size.display_w_1600]
    image_paths: dict[state.Size, Path] = {}
    out_dir = dest_dir if dest_dir is not None else Path(tempfile.gettempdir())
    out_dir.mkdir(parents=True, exist_ok=True)

    with Image.open(local_filename) as raw_image:
        icc_profile = raw_image.info.get("icc_profile")
        if not isinstance(icc_profile, bytes):
            icc_profile = None

        oriented = ImageOps.exif_transpose(raw_image)
        rgb_image = _to_rgb(oriented)

        original_path = out_dir / f"{local_filename.stem}_o.jpg"
        _save_jpeg(rgb_image, original_path, quality=92, icc_profile=icc_profile)
        image_paths[state.Size.original] = original_path

        real_w, real_h = rgb_image.size
        for size_to_generate in sizes_to_generate:
            w = size_to_generate.max_width
            if w >= real_w:
                # Avoid upscaling or uploading duplicate copies of original
                continue

            scaled = rgb_image.copy()
            target_h = max(1, int(real_h * (w / real_w)))
            scaled.thumbnail((w, target_h), Image.Resampling.LANCZOS)
            scaled_path = (
                out_dir / f"{local_filename.stem}{size_to_generate.path_suffix}.jpg"
            )
            _save_jpeg(scaled, scaled_path, quality=85, icc_profile=icc_profile)
            image_paths[size_to_generate] = scaled_path

    return image_paths
