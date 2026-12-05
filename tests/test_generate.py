from __future__ import annotations

import datetime
import uuid
from pathlib import Path

from pxl import generate, state

DESIGN_DIR = Path(__file__).resolve().parent.parent / "design"


def _make_overview() -> state.Overview:
    img1 = state.Image(
        remote_uuid=uuid.UUID("11111111-1111-1111-1111-111111111111"),
        available_sizes=[
            state.Size.original,
            state.Size.display_w_1600,
            state.Size.thumbnail_w_400,
        ],
    )
    img2 = state.Image(
        remote_uuid=uuid.UUID("22222222-2222-2222-2222-222222222222"),
        available_sizes=[state.Size.original, state.Size.thumbnail_w_400],
    )
    album = state.Album(
        created=datetime.datetime(2025, 8, 20, 12, 0),
        images=[img1, img2],
        name_display="Summer Gala",
        name_nav="summer-gala",
    )
    return state.Overview(albums=[album])


def test_deterministic_mtime_identical_across_clean_builds(tmp_path: Path) -> None:
    overview = _make_overview()
    build_a = tmp_path / "build_a"
    build_b = tmp_path / "build_b"

    generate.build(
        overview=overview,
        output_dir=build_a,
        template_dir=DESIGN_DIR,
        bucket_puburl="https://example.com",
        public_image_url="",
        site_title="My Gallery",
    )
    generate.build(
        overview=overview,
        output_dir=build_b,
        template_dir=DESIGN_DIR,
        bucket_puburl="https://example.com",
        public_image_url="",
        site_title="My Gallery",
    )

    files_a = sorted(p.relative_to(build_a) for p in build_a.rglob("*") if p.is_file())
    files_b = sorted(p.relative_to(build_b) for p in build_b.rglob("*") if p.is_file())
    assert files_a == files_b

    for rel in files_a:
        stat_a = (build_a / rel).stat()
        stat_b = (build_b / rel).stat()
        assert stat_a.st_size == stat_b.st_size
        assert int(stat_a.st_mtime) == int(stat_b.st_mtime)


def test_incremental_build_skips_unchanged_and_prunes_stale(tmp_path: Path) -> None:
    overview = _make_overview()
    out_dir = tmp_path / "build"

    first = generate.build(
        overview=overview,
        output_dir=out_dir,
        template_dir=DESIGN_DIR,
        bucket_puburl="https://example.com",
        public_image_url="",
    )
    assert first.written > 0
    assert first.unchanged == 0
    assert first.removed == 0

    second = generate.build(
        overview=overview,
        output_dir=out_dir,
        template_dir=DESIGN_DIR,
        bucket_puburl="https://example.com",
        public_image_url="",
    )
    assert second.written == 0
    assert second.unchanged == first.written
    assert second.removed == 0

    # Add a stale file/dir and remove the album -> stale files get pruned
    stale = out_dir / "old-album" / "index.html"
    stale.parent.mkdir(parents=True)
    stale.write_text("stale")

    third = generate.build(
        overview=state.Overview.empty(),
        output_dir=out_dir,
        template_dir=DESIGN_DIR,
        bucket_puburl="https://example.com",
        public_image_url="",
    )
    assert third.written == 1  # only index.html changed
    assert third.removed == 4  # stale + album index + 2 photo pages
    assert not (out_dir / "old-album").exists()
    assert not (out_dir / "summer-gala").exists()


def test_templates_render_title_1_indexed_photo_and_empty_album(tmp_path: Path) -> None:
    overview = _make_overview()
    empty_album = state.Album(
        created=datetime.datetime(2025, 9, 1),
        images=[],
        name_display="Empty Album",
        name_nav="empty-album",
    )
    overview = overview.add_or_replace_album(empty_album)

    out_dir = tmp_path / "build"
    generate.build(
        overview=overview,
        output_dir=out_dir,
        template_dir=DESIGN_DIR,
        bucket_puburl="https://example.com",
        public_image_url="",
        site_title="Sticky Photos",
    )

    index_html = (out_dir / "index.html").read_text()
    assert "<title>Sticky Photos</title>" in index_html
    assert '<h1 class="site-title">Sticky Photos</h1>' in index_html
    assert "2025\u20132026" in index_html
    assert "Aug 20, 2025" in index_html
    assert "2 photos" in index_html
    assert "album-cover-empty" in index_html
    assert (out_dir / "js" / "index.js").is_file()

    album_html = (out_dir / "summer-gala" / "index.html").read_text()
    assert 'id="p-11111111-1111-1111-1111-111111111111"' in album_html
    assert 'href="/summer-gala/11111111-1111-1111-1111-111111111111/"' in album_html
    assert 'alt="Summer Gala — photo 1 of 2"' in album_html

    empty_album_html = (out_dir / "empty-album" / "index.html").read_text()
    assert "This album has no photos yet." in empty_album_html

    photo1_html = (
        out_dir / "summer-gala" / "11111111-1111-1111-1111-111111111111" / "index.html"
    ).read_text()
    assert "<title>Summer Gala - 1 / 2</title>" in photo1_html
    assert 'href="/summer-gala/#p-11111111-1111-1111-1111-111111111111"' in photo1_html
    assert 'href="/summer-gala/22222222-2222-2222-2222-222222222222/"' in photo1_html
    assert (
        '<link rel="prefetch" href="/summer-gala/22222222-2222-2222-2222-222222222222/">'
        in photo1_html
    )
    assert "1 / 2" in photo1_html
    assert 'alt="Summer Gala — photo 1 of 2"' in photo1_html
    assert "download" in photo1_html
    assert 'property="og:' not in photo1_html

    photo2_html = (
        out_dir / "summer-gala" / "22222222-2222-2222-2222-222222222222" / "index.html"
    ).read_text()
    assert "<title>Summer Gala - 2 / 2</title>" in photo2_html
    assert "2 / 2" in photo2_html
    assert 'aria-disabled="true"' in photo2_html


def test_empty_gallery_renders_empty_state(tmp_path: Path) -> None:
    out_dir = tmp_path / "build"
    generate.build(
        overview=state.Overview.empty(),
        output_dir=out_dir,
        template_dir=DESIGN_DIR,
        bucket_puburl="https://example.com",
        public_image_url="",
        site_title="Empty Gallery",
    )
    index_html = (out_dir / "index.html").read_text()
    assert "No albums yet." in index_html
