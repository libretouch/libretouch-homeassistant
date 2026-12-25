"""Presents presets, sources and their items in the media browser."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Self
from urllib.parse import parse_qs, urlencode

from homeassistant.components.media_player import BrowseMedia, MediaClass

from . import pictures

# The media content types. A preset's id is its number; that of anything else
# says where it is in which source.
PRESET = "preset"
ITEM = "item"

# Turns a content type and id, and the `artwork_url` or the icon of a source,
# into what a browser can load.
type Thumbnail = Callable[[str, str, str | None], str | None]


@dataclass(frozen=True, kw_only=True)
class Target:
    """What a media content id stands for."""

    preset: int | None = None
    source: str = ""
    path: str = ""
    item: str | None = None

    @property
    def content_id(self) -> str:
        """Write it as a media content id."""
        parts = {"source": self.source, "path": self.path, "item": self.item}
        return urlencode({key: value for key, value in parts.items() if value})

    @classmethod
    def parse(cls, content_type: str | None, content_id: str) -> Self:
        """Read a media content id."""
        if content_type == PRESET:
            slot = int(content_id)
            if not 1 <= slot <= 6:
                raise ValueError("no such preset")
            return cls(preset=slot)
        parts = {key: values[0] for key, values in parse_qs(content_id).items()}
        if content_type != ITEM or "source" not in parts:
            raise ValueError("not a media content id of ours")
        return cls(
            source=parts["source"],
            path=parts.get("path", ""),
            item=parts.get("item"),
        )


def root(
    presets: list[dict[str, Any]],
    sources: list[dict[str, Any]],
    thumbnail: Thumbnail,
) -> BrowseMedia:
    """List the assigned presets and all sources."""
    icons = {source["id"]: pictures.name(source) for source in sources}
    children = [
        BrowseMedia(
            media_class=MediaClass.MUSIC,
            media_content_type=PRESET,
            media_content_id=str(preset["slot"]),
            title=f"{preset['slot']}: {preset.get('title') or preset['source_id']}",
            can_play=preset["availability"] == "available",
            can_expand=False,
            # Older speaker software keeps no pictures with its presets.
            thumbnail=thumbnail(
                PRESET,
                str(preset["slot"]),
                preset.get("artwork_url") or icons.get(preset["source_id"]),
            ),
        )
        for preset in presets
        if preset["availability"] != "empty"
    ]
    children += [
        BrowseMedia(
            media_class=MediaClass.DIRECTORY if source["browsable"] else MediaClass.APP,
            media_content_type=ITEM,
            media_content_id=(content_id := Target(source=source["id"]).content_id),
            title=source["name"],
            can_play=True,
            can_expand=source["browsable"],
            can_search=source["searchable"],
            thumbnail=thumbnail(ITEM, content_id, icons[source["id"]]),
        )
        for source in sources
    ]
    return BrowseMedia(
        media_class=MediaClass.DIRECTORY,
        media_content_type="",
        media_content_id="",
        title="libretouch",
        can_play=False,
        can_expand=True,
        can_search=any(source["searchable"] for source in sources),
        children=children,
    )


def container(
    target: Target,
    items: list[dict[str, Any]],
    source: dict[str, Any],
    thumbnail: Thumbnail,
) -> BrowseMedia:
    """List what is in a container of a source."""
    return BrowseMedia(
        media_class=MediaClass.DIRECTORY,
        media_content_type=ITEM,
        media_content_id=target.content_id,
        title=source["name"],
        can_play=False,
        can_expand=True,
        can_search=source["searchable"],
        children=[item(target.source, entry, thumbnail) for entry in items],
    )


def item(source_id: str, entry: dict[str, Any], thumbnail: Thumbnail) -> BrowseMedia:
    """Present an item, which can be a container, playable, or both."""
    path = entry.get("container_path")
    title = entry["title"]
    if subtitle := entry.get("subtitle"):
        title = f"{title} – {subtitle}"
    content_id = Target(
        source=source_id, path=path or "", item=entry.get("id")
    ).content_id
    return BrowseMedia(
        media_class=MediaClass.DIRECTORY if path else MediaClass.MUSIC,
        media_content_type=ITEM,
        media_content_id=content_id,
        title=title,
        can_play=bool(entry.get("id")),
        can_expand=bool(path),
        thumbnail=thumbnail(ITEM, content_id, entry.get("artwork_url")),
    )
