from __future__ import annotations

import datetime
from pathlib import Path

import pillow_heif
from PIL import Image

from pxl import compress, state


def test_find_images_and_summarize_formats(tmp_path: Path) -> None:
    (tmp_path / "a.jpg").write_bytes(b"")
    (tmp_path / "b.JPEG").write_bytes(b"")
    (tmp_path / "c.png").write_bytes(b"")
    (tmp_path / "d.HEIC").write_bytes(b"")
    (tmp_path / "e.webp").write_bytes(b"")
    (tmp_path / "notes.txt").write_bytes(b"")
    (tmp_path / "nested").mkdir()
    (tmp_path / "nested" / "ignored.jpg").write_bytes(b"")

    found = compress.find_images(tmp_path)
    assert [p.name for p in found] == ["a.jpg", "b.JPEG", "c.png", "d.HEIC", "e.webp"]

    summary = compress.summarize_formats(found)
    assert summary == {"JPG": 2, "PNG": 1, "HEIC": 1, "WebP": 1}


def test_compress_rgba_png_composites_onto_white_and_converts_to_jpeg(
    tmp_path: Path,
) -> None:
    src = tmp_path / "transparent.png"
    out_dir = tmp_path / "out"
    # 2000x1000 RGBA image: left half transparent, right half red
    img = Image.new("RGBA", (2000, 1000), (0, 0, 0, 0))
    for x in range(1000, 2000):
        for y in range(1000):
            img.putpixel((x, y), (255, 0, 0, 255))
    img.save(src, format="PNG")

    variants = compress.compress_image(src, out_dir)
    assert set(variants.keys()) == {
        state.Size.original,
        state.Size.display_w_1600,
        state.Size.thumbnail_w_400,
    }

    with Image.open(variants[state.Size.original]) as orig:
        assert orig.format == "JPEG"
        assert orig.mode == "RGB"
        assert orig.size == (2000, 1000)
        # Transparent pixel composited onto white (near 255, 255, 255)
        r, g, b = orig.getpixel((10, 10))
        assert r > 245 and g > 245 and b > 245

    with Image.open(variants[state.Size.display_w_1600]) as disp:
        assert disp.format == "JPEG"
        assert disp.size == (1600, 800)

    with Image.open(variants[state.Size.thumbnail_w_400]) as thumb:
        assert thumb.format == "JPEG"
        assert thumb.size == (400, 200)


def test_compress_heic_and_webp_to_jpeg(tmp_path: Path) -> None:
    # Create a real HEIC image using pillow-heif
    heic_path = tmp_path / "iphone.heic"
    rgb = Image.new("RGB", (800, 600), (30, 120, 210))
    heif_file = pillow_heif.from_pillow(rgb)
    heif_file.save(str(heic_path))

    heic_variants = compress.compress_image(heic_path, tmp_path / "heic_out")
    # 800px wide -> original + thumbnail_w_400 (no upscaled display_w_1600!)
    assert set(heic_variants.keys()) == {
        state.Size.original,
        state.Size.thumbnail_w_400,
    }
    with Image.open(heic_variants[state.Size.original]) as orig:
        assert orig.format == "JPEG"
        assert orig.size == (800, 600)

    # Create a WebP image
    webp_path = tmp_path / "photo.webp"
    Image.new("RGB", (300, 200), (10, 200, 50)).save(webp_path, format="WEBP")

    webp_variants = compress.compress_image(webp_path, tmp_path / "webp_out")
    # 300px wide -> only original (neither 400 nor 1600 should upscale)
    assert set(webp_variants.keys()) == {state.Size.original}
    with Image.open(webp_variants[state.Size.original]) as orig:
        assert orig.format == "JPEG"
        assert orig.size == (300, 200)


def test_compress_exif_transpose_and_strips_metadata(tmp_path: Path) -> None:
    src = tmp_path / "rotated.jpg"
    img = Image.new("RGB", (600, 300), (100, 150, 200))
    exif = Image.Exif()
    exif[274] = 6  # Rotate 90 CW -> 600x300 becomes 300x600
    exif[306] = "2024:07:15 18:30:00"
    exif[271] = "SecretCamera"
    img.save(src, format="JPEG", exif=exif.tobytes())

    variants = compress.compress_image(src, tmp_path / "out")
    with Image.open(variants[state.Size.original]) as orig:
        assert orig.size == (300, 600)
        # EXIF metadata (camera make, date, orientation) should be stripped
        assert len(orig.getexif()) == 0


def test_extract_capture_date_returns_median(tmp_path: Path) -> None:
    dates = [
        ("img1.jpg", "2024:06:10 10:00:00"),
        ("img2.jpg", "2024:06:12 14:30:00"),
        ("img3.jpg", "2024:06:15 20:00:00"),
        ("bogus.jpg", "1970:01:01 00:00:00"),
    ]
    paths: list[Path] = []
    for name, dt_str in dates:
        p = tmp_path / name
        img = Image.new("RGB", (100, 100), (0, 0, 0))
        exif = Image.Exif()
        exif[306] = dt_str
        img.save(p, format="JPEG", exif=exif.tobytes())
        paths.append(p)

    # Also add a PNG without EXIF
    no_exif = tmp_path / "plain.png"
    Image.new("RGB", (100, 100), (255, 255, 255)).save(no_exif, format="PNG")
    paths.append(no_exif)

    detected = compress.extract_capture_date(paths)
    assert detected == datetime.datetime(2024, 6, 12, 14, 30, 0)
