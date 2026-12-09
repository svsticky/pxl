from __future__ import annotations

import datetime
import re
import unicodedata
import uuid
from dataclasses import dataclass
from enum import Enum, auto
from typing import Any

_MONTHS = (
    "Jan",
    "Feb",
    "Mar",
    "Apr",
    "May",
    "Jun",
    "Jul",
    "Aug",
    "Sep",
    "Oct",
    "Nov",
    "Dec",
)

RESERVED_SLUGS: frozenset[str] = frozenset({"css", "js"})


def _sort_key_created(album: Album) -> datetime.datetime:
    dt = album.created
    if dt.tzinfo is not None:
        return dt.astimezone(datetime.UTC).replace(tzinfo=None)
    return dt


def slugify(name: str) -> str:
    """Convert an album display name into a URL- and filesystem-safe slug."""
    normalized = (
        unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode("ascii")
    )
    slug = re.sub(r"[^a-z0-9]+", "-", normalized.lower()).strip("-")
    return slug or "album"


class Size(Enum):
    original = auto()
    display_w_1600 = auto()
    thumbnail_w_400 = auto()

    @property
    def path_suffix(self) -> str:
        res_dict = {
            Size.original: "_o",
            Size.display_w_1600: "_w_1600",
            Size.thumbnail_w_400: "_w_400",
        }
        return res_dict[self]

    @property
    def max_width(self) -> int:
        size_switch = {
            # Not actually unlimited but people shouldn't be stupid
            # like this. Browsers don't accept these huge images.
            Size.original: 10_000_000,
            Size.display_w_1600: 1600,
            Size.thumbnail_w_400: 400,
        }
        return size_switch[self]


@dataclass
class Image:
    # The UUID derives the remote filename for the original, detail
    # and thumbnail versions of the image.
    remote_uuid: uuid.UUID
    available_sizes: list[Size]
    source_hash: str | None = None

    @classmethod
    def from_json(cls, json: Any) -> Image | None:
        if not isinstance(json, dict):
            return None
        try:
            available_sizes = json.get("available_sizes", ["original"])
            if not isinstance(available_sizes, list) or not all(
                isinstance(x, str) for x in available_sizes
            ):
                return None
            sizes_parsed = [Size[x] for x in available_sizes]

            source_hash = json.get("source_hash")
            if source_hash is not None and not isinstance(source_hash, str):
                return None

            raw_uuid = json["remote_uuid"]
            if not isinstance(raw_uuid, str):
                return None

            return cls(
                remote_uuid=uuid.UUID(raw_uuid),
                available_sizes=sizes_parsed,
                source_hash=source_hash,
            )
        except (KeyError, ValueError, TypeError):
            return None

    def to_json(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "remote_uuid": self.remote_uuid.hex,
            "available_sizes": [x.name for x in self.available_sizes],
        }
        if self.source_hash is not None:
            data["source_hash"] = self.source_hash
        return data

    def get_name(self, size_name: str) -> str:
        try:
            size = Size[size_name]
            if size in self.available_sizes:
                return f"{self.remote_uuid}{size.path_suffix}"
            return f"{self.remote_uuid}{Size.original.path_suffix}"
        except KeyError:
            return f"{self.remote_uuid}{Size.original.path_suffix}"


@dataclass
class Album:
    created: datetime.datetime
    images: list[Image]
    name_display: str
    name_nav: str

    @property
    def created_human(self) -> str:
        month = _MONTHS[self.created.month - 1]
        return f"{month} {self.created.day:02d}, {self.created.year}"

    @property
    def academic_year_start(self) -> int:
        """Return the starting calendar year of the Aug 1 – Jul 31 academic year."""
        return self.created.year if self.created.month >= 8 else self.created.year - 1

    @property
    def academic_year_label(self) -> str:
        """Format the academic year label, e.g. '2025–2026'."""
        start = self.academic_year_start
        return f"{start}\u2013{start + 1}"

    @classmethod
    def from_json(cls, json: Any) -> Album | None:
        if not isinstance(json, dict):
            return None
        try:
            name_display = json["name_display"]
            name_nav = json["name_nav"]
            raw_images = json["images"]
            raw_created = json["created"]
            if (
                not isinstance(name_display, str)
                or not isinstance(name_nav, str)
                or not isinstance(raw_images, list)
                or not isinstance(raw_created, str)
            ):
                return None

            images: list[Image] = []
            for raw_img in raw_images:
                parsed_img = Image.from_json(raw_img)
                if parsed_img is None:
                    return None
                images.append(parsed_img)

            return cls(
                images=images,
                name_display=name_display,
                name_nav=name_nav,
                created=datetime.datetime.fromisoformat(raw_created),
            )
        except (KeyError, ValueError, TypeError):
            return None

    def to_json(self) -> dict[str, Any]:
        return {
            "images": [image.to_json() for image in self.images],
            "name_nav": self.name_nav,
            "name_display": self.name_display,
            "created": self.created.isoformat(timespec="seconds"),
        }

    def add_image(self, image: Image) -> Album:
        return Album(
            images=self.images + [image],
            name_display=self.name_display,
            created=self.created,
            name_nav=self.name_nav,
        )

    def add_images(self, new_images: list[Image]) -> Album:
        return Album(
            images=self.images + new_images,
            name_display=self.name_display,
            created=self.created,
            name_nav=self.name_nav,
        )


@dataclass
class Overview:
    albums: list[Album]

    @classmethod
    def from_json(cls, json: Any) -> Overview | None:
        if not isinstance(json, dict):
            return None
        try:
            raw_albums = json["albums"]
            if not isinstance(raw_albums, list):
                return None
            albums: list[Album] = []
            for raw_album in raw_albums:
                parsed_album = Album.from_json(raw_album)
                if parsed_album is None:
                    return None
                albums.append(parsed_album)
            return cls(albums=albums)
        except (KeyError, ValueError, TypeError):
            return None

    def to_json(self) -> dict[str, Any]:
        return {"albums": [album.to_json() for album in self.albums]}

    def sorted_albums(self) -> list[Album]:
        return sorted(self.albums, key=_sort_key_created, reverse=True)

    def albums_by_academic_year(self) -> list[tuple[str, list[Album]]]:
        """Group albums by academic year (Aug 1 – Jul 31), newest year and album first."""
        grouped: dict[int, list[Album]] = {}
        for album in self.sorted_albums():
            grouped.setdefault(album.academic_year_start, []).append(album)
        return [
            (grouped[year][0].academic_year_label, grouped[year])
            for year in sorted(grouped, reverse=True)
        ]

    def add_or_replace_album(self, new_album: Album) -> Overview:
        albums = [
            album
            for album in self.albums
            if album.name_display != new_album.name_display
        ]
        return Overview(albums=albums + [new_album])

    def get_album_by_name(self, album_name: str) -> Album | None:
        for album in self.albums:
            if album.name_display == album_name:
                return album

        return None

    def find_album(self, query: str) -> Album | None:
        """Find an album by exact display name, slug, or case-insensitive display name."""
        exact = self.get_album_by_name(query)
        if exact is not None:
            return exact

        for album in self.albums:
            if album.name_nav == query:
                return album

        query_lower = query.lower()
        for album in self.albums:
            if album.name_display.lower() == query_lower:
                return album

        return None

    def unique_slug(self, name_display: str, exclude: Album | None = None) -> str:
        """Return a unique URL-safe slug for `name_display`."""
        base = slugify(name_display)
        used_slugs = set(RESERVED_SLUGS) | {
            album.name_nav
            for album in self.albums
            if exclude is None or album.name_display != exclude.name_display
        }
        if base not in used_slugs:
            return base

        counter = 2
        while f"{base}-{counter}" in used_slugs:
            counter += 1
        return f"{base}-{counter}"

    def edit_album(self, old_album: Album, new_album: Album) -> Overview:
        albums = [
            album if album.name_display != old_album.name_display else new_album
            for album in self.albums
        ]
        return Overview(albums=albums)

    def remove_album(self, album_to_remove: Album) -> Overview:
        albums = [
            album
            for album in self.albums
            if album.name_display != album_to_remove.name_display
        ]
        return Overview(albums=albums)

    @classmethod
    def empty(cls) -> Overview:
        return cls(albums=[])
