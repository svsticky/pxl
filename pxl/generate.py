from __future__ import annotations

import hashlib
import logging
import os
from dataclasses import dataclass
from pathlib import Path

import jinja2

from pxl import state

logger = logging.getLogger("pxl")

# Deterministic past mtime window: 2020-01-01T00:00:00Z .. 2025-01-01T00:00:00Z.
# Identical content always receives the exact same (size, mtime) across machines
# and rebuilds, allowing `rsync --times` to skip unchanged files in O(1) stat().
_MTIME_BASE = 1577836800
_MTIME_SPAN = 157680000


@dataclass
class BuildStats:
    written: int = 0
    unchanged: int = 0
    removed: int = 0


def deterministic_mtime(content: bytes) -> int:
    """Derive a deterministic past Unix timestamp from file content bytes."""
    digest = hashlib.blake2b(content, digest_size=8).digest()
    return _MTIME_BASE + (int.from_bytes(digest, "big") % _MTIME_SPAN)


def _write_if_changed(path: Path, content: bytes) -> bool:
    """
    Write `content` to `path` only if missing or changed, always setting
    its deterministic mtime. Returns True if written, False if unchanged.
    """
    expected_mtime = deterministic_mtime(content)

    if path.is_file():
        try:
            if path.read_bytes() == content:
                if int(path.stat().st_mtime) != expected_mtime:
                    os.utime(path, (expected_mtime, expected_mtime))
                return False
        except OSError:
            pass

    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    os.utime(path, (expected_mtime, expected_mtime))
    return True


def _sync_static_assets(
    template_dir: Path,
    output_dir: Path,
    expected_files: set[Path],
    stats: BuildStats,
) -> None:
    """Incrementally sync static template assets (css, js, 404.html)."""
    static_sources: list[tuple[Path, Path]] = []
    for subdir_name in ("css", "js"):
        src_subdir = template_dir / subdir_name
        if src_subdir.is_dir():
            for src_file in sorted(src_subdir.rglob("*")):
                if src_file.is_file():
                    rel = src_file.relative_to(template_dir)
                    static_sources.append((src_file, output_dir / rel))

    not_found = template_dir / "404.html"
    if not_found.is_file():
        static_sources.append((not_found, output_dir / "404.html"))

    for src_file, dest_file in static_sources:
        expected_files.add(dest_file.resolve())
        if _write_if_changed(dest_file, src_file.read_bytes()):
            stats.written += 1
        else:
            stats.unchanged += 1


def _prune_stale(
    output_dir: Path, expected_files: set[Path], stats: BuildStats
) -> None:
    """Remove files and empty directories in `output_dir` no longer in the build."""
    root_resolved = output_dir.resolve()
    for dirpath_str, _dirnames, filenames in os.walk(output_dir, topdown=False):
        dirpath = Path(dirpath_str)
        for filename in filenames:
            file_path = dirpath / filename
            if file_path.resolve() not in expected_files:
                file_path.unlink()
                stats.removed += 1

        if dirpath.resolve() != root_resolved:
            try:
                dirpath.rmdir()
            except OSError:
                # Directory still contains expected files.
                pass


def _validate_album_slug(name_nav: str, output_dir: Path, seen_slugs: set[str]) -> Path:
    """Validate that an album slug is safe, unique, and stays inside `output_dir`."""
    if not name_nav or "/" in name_nav or "\\" in name_nav or name_nav in (".", ".."):
        raise ValueError(f"Unsafe album slug: {name_nav!r}")
    if name_nav in state.RESERVED_SLUGS:
        raise ValueError(
            f"Album slug {name_nav!r} collides with a reserved static directory"
        )
    if name_nav in seen_slugs:
        raise ValueError(f"Duplicate album slug: {name_nav!r}")

    album_dir = output_dir / name_nav
    if album_dir.resolve().parent != output_dir.resolve():
        raise ValueError(f"Album slug {name_nav!r} resolves outside output directory")

    seen_slugs.add(name_nav)
    return album_dir


def build(
    overview: state.Overview,
    output_dir: Path,
    template_dir: Path,
    bucket_puburl: str,
    public_image_url: str,
    site_title: str = "Photos",
) -> BuildStats:
    """Incrementally build a static site with deterministic content-based mtimes."""
    env = jinja2.Environment(autoescape=True)
    index_template = load_template(template_dir / "index.html.j2", env=env)
    album_template = load_template(template_dir / "album.html.j2", env=env)
    photo_template = load_template(template_dir / "photo.html.j2", env=env)

    output_dir.mkdir(parents=True, exist_ok=True)
    stats = BuildStats()
    expected_files: set[Path] = set()

    def _emit(dest: Path, html: str) -> None:
        expected_files.add(dest.resolve())
        if _write_if_changed(dest, html.encode("utf-8")):
            stats.written += 1
        else:
            stats.unchanged += 1

    _sync_static_assets(template_dir, output_dir, expected_files, stats)

    img_baseurl = (public_image_url or bucket_puburl).rstrip("/")

    album_groups = overview.albums_by_academic_year()
    total_photos = sum(len(album.images) for album in overview.albums)

    _emit(
        output_dir / "index.html",
        index_template.render(
            overview=overview,
            album_groups=album_groups,
            total_photos=total_photos,
            img_baseurl=img_baseurl,
            site_title=site_title,
        ),
    )

    seen_slugs: set[str] = set()
    for album in overview.albums:
        album_dir = _validate_album_slug(album.name_nav, output_dir, seen_slugs)
        _emit(
            album_dir / "index.html",
            album_template.render(
                album=album,
                img_baseurl=img_baseurl,
                site_title=site_title,
            ),
        )

        total_images = len(album.images)
        for i, image in enumerate(album.images):
            image_dir = album_dir / str(image.remote_uuid)
            title = f"{album.name_display} - {i + 1} / {total_images}"

            img_prev = album.images[i - 1] if i - 1 >= 0 else None
            img_next = album.images[i + 1] if i + 1 < total_images else None

            _emit(
                image_dir / "index.html",
                photo_template.render(
                    img=image,
                    img_prev=img_prev,
                    img_next=img_next,
                    img_baseurl=img_baseurl,
                    album=album,
                    album_name=album.name_nav,
                    photo_index=i + 1,
                    total_images=total_images,
                    site_title=site_title,
                    title=title,
                ),
            )

    _prune_stale(output_dir, expected_files, stats)
    logger.info(
        "Build finished in %s: %d written, %d unchanged, %d removed",
        output_dir,
        stats.written,
        stats.unchanged,
        stats.removed,
    )
    return stats


def load_template(
    template_file: Path, *, env: jinja2.Environment | None = None
) -> jinja2.Template:
    """Load a Jinja template from a file with HTML autoescaping enabled."""
    jinja_env = env if env is not None else jinja2.Environment(autoescape=True)
    with template_file.open(encoding="utf-8") as f:
        return jinja_env.from_string(f.read())
