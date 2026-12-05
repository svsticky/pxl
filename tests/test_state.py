from __future__ import annotations

import datetime
import uuid

from pxl import state


def test_slugify_handles_special_chars_and_accents() -> None:
    assert state.slugify("Board 2025/2026") == "board-2025-2026"
    assert state.slugify("Café & Drinks! #1") == "cafe-drinks-1"
    assert state.slugify("   Multiple   Spaces  ") == "multiple-spaces"
    assert state.slugify("🎉🎊") == "album"


def test_unique_slug_avoids_collisions() -> None:
    album_a = state.Album(
        created=datetime.datetime(2025, 5, 1),
        images=[],
        name_display="Summer Camp",
        name_nav="summer-camp",
    )
    album_b = state.Album(
        created=datetime.datetime(2025, 6, 1),
        images=[],
        name_display="Summer Camp 2",
        name_nav="summer-camp-2",
    )
    overview = state.Overview(albums=[album_a, album_b])

    assert overview.unique_slug("Summer Camp!") == "summer-camp-3"
    assert overview.unique_slug("Summer Camp", exclude=album_a) == "summer-camp"
    assert overview.unique_slug("Winter Trip") == "winter-trip"


def test_created_human_is_locale_independent() -> None:
    album = state.Album(
        created=datetime.datetime(2018, 1, 25, 14, 30),
        images=[],
        name_display="Test",
        name_nav="test",
    )
    assert album.created_human == "Jan 25, 2018"

    dec_album = state.Album(
        created=datetime.datetime(2026, 12, 5, 9, 0),
        images=[],
        name_display="Dec",
        name_nav="dec",
    )
    assert dec_album.created_human == "Dec 05, 2026"


def test_image_json_roundtrip_and_backwards_compat() -> None:
    uid = uuid.uuid4()
    legacy_json = {
        "remote_uuid": uid.hex,
        "available_sizes": ["original", "thumbnail_w_400"],
    }
    parsed = state.Image.from_json(legacy_json)
    assert parsed is not None
    assert parsed.remote_uuid == uid
    assert parsed.source_hash is None
    assert "source_hash" not in parsed.to_json()

    # Fallback when requesting unavailable or invalid size
    assert parsed.get_name("display_w_1600") == f"{uid}_o"
    assert parsed.get_name("nonexistent_size") == f"{uid}_o"
    assert parsed.get_name("thumbnail_w_400") == f"{uid}_w_400"

    hashed = state.Image(
        remote_uuid=uid,
        available_sizes=[state.Size.original],
        source_hash="abc123",
    )
    roundtripped = state.Image.from_json(hashed.to_json())
    assert roundtripped is not None
    assert roundtripped.source_hash == "abc123"


def test_find_album_matches_display_slug_and_case_insensitive() -> None:
    album = state.Album(
        created=datetime.datetime(2025, 3, 10),
        images=[],
        name_display="Board Weekend 2025",
        name_nav="board-weekend-2025",
    )
    overview = state.Overview(albums=[album])

    assert overview.find_album("Board Weekend 2025") == album
    assert overview.find_album("board-weekend-2025") == album
    assert overview.find_album("board weekend 2025") == album
    assert overview.find_album("does-not-exist") is None


def test_academic_year_boundaries_and_grouping() -> None:
    jul_31 = state.Album(
        created=datetime.datetime(2025, 7, 31, 23, 59),
        images=[],
        name_display="End of Year BBQ",
        name_nav="end-of-year-bbq",
    )
    aug_1 = state.Album(
        created=datetime.datetime(2025, 8, 1, 0, 0),
        images=[],
        name_display="Intro Camp",
        name_nav="intro-camp",
    )
    feb_14 = state.Album(
        created=datetime.datetime(2026, 2, 14, 18, 0),
        images=[],
        name_display="Winter Gala",
        name_nav="winter-gala",
    )

    assert jul_31.academic_year_start == 2024
    assert jul_31.academic_year_label == "2024\u20132025"
    assert aug_1.academic_year_start == 2025
    assert aug_1.academic_year_label == "2025\u20132026"
    assert feb_14.academic_year_start == 2025
    assert feb_14.academic_year_label == "2025\u20132026"

    overview = state.Overview(albums=[jul_31, aug_1, feb_14])
    groups = overview.albums_by_academic_year()
    assert [label for label, _ in groups] == ["2025\u20132026", "2024\u20132025"]
    assert [a.name_display for a in groups[0][1]] == ["Winter Gala", "Intro Camp"]
    assert [a.name_display for a in groups[1][1]] == ["End of Year BBQ"]
    assert state.Overview.empty().albums_by_academic_year() == []
