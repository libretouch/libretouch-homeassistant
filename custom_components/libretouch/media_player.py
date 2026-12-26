"""The speaker as a media player."""

from __future__ import annotations

import asyncio
from datetime import datetime
import logging
from typing import Any

from homeassistant.components.media_player import (
    BrowseMedia,
    MediaPlayerDeviceClass,
    MediaPlayerEntity,
    MediaPlayerEntityFeature as Feature,
    MediaPlayerState,
    MediaType,
    SearchMedia,
    SearchMediaQuery,
)
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import browse
from .api import ConnectionFailed, SpeakerError
from .const import DOMAIN
from .coordinator import LibretouchConfigEntry, LibretouchCoordinator
from .entity import LibretouchEntity

_LOGGER = logging.getLogger(__name__)

PARALLEL_UPDATES = 0

# The speaker's own volume keys go to the next multiple of this as well.
VOLUME_STEP = 5

STATES = {
    "playing": MediaPlayerState.PLAYING,
    "paused": MediaPlayerState.PAUSED,
    # Not BUFFERING: the frontend has no buttons for that, so they would vanish
    # for a moment whenever a station connects.
    "buffering": MediaPlayerState.PLAYING,
    "stopped": MediaPlayerState.IDLE,
}


async def async_setup_entry(
    hass: HomeAssistant,
    entry: LibretouchConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the media player."""
    async_add_entities([LibretouchMediaPlayer(entry.runtime_data)])


class LibretouchMediaPlayer(LibretouchEntity, MediaPlayerEntity):
    """The speaker."""

    _attr_name = None
    _attr_device_class = MediaPlayerDeviceClass.SPEAKER
    _attr_media_content_type = MediaType.MUSIC
    _attr_volume_step = VOLUME_STEP / 100

    def __init__(self, coordinator: LibretouchCoordinator) -> None:
        """Show the playback state."""
        super().__init__(coordinator, "playback", "media_player")
        self._speaker = coordinator.speaker

    @property
    def _track(self) -> dict[str, Any]:
        return self.resource.get("track") or {}

    @property
    def supported_features(self) -> Feature:
        """What works now: a live stream has no positions and no next track."""
        features = (
            Feature.TURN_ON
            | Feature.TURN_OFF
            | Feature.VOLUME_SET
            | Feature.VOLUME_STEP
            | Feature.VOLUME_MUTE
            | Feature.PLAY
            | Feature.PAUSE
            | Feature.STOP
            | Feature.SELECT_SOURCE
            | Feature.PLAY_MEDIA
            | Feature.BROWSE_MEDIA
            | Feature.SEARCH_MEDIA
        )
        # Older speakers do not tell, and ignore what the source cannot do.
        source = self._active_source
        if (
            self._track.get("duration_ms")
            and not self._track.get("live")
            and source.get("can_seek", True)
        ):
            features |= Feature.SEEK
        if source and source.get("can_next", True):
            features |= Feature.NEXT_TRACK
        if source and source.get("can_previous", True):
            features |= Feature.PREVIOUS_TRACK
        return features

    @property
    def _active_source(self) -> dict[str, Any]:
        active = self.resource.get("source")
        sources = self.coordinator.data["sources"]
        return next((source for source in sources if source["id"] == active), {})

    @property
    def state(self) -> MediaPlayerState | None:
        """Off means standby."""
        if self.coordinator.data["power"]["mode"] != "active":
            return MediaPlayerState.OFF
        return STATES.get(self.resource["status"])

    @property
    def volume_level(self) -> float:
        """The volume, from 0 to 1."""
        return self.coordinator.data["volume"]["level"] / 100

    @property
    def is_volume_muted(self) -> bool:
        """Whether the speaker is muted."""
        return self.coordinator.data["volume"]["muted"]

    @property
    def media_title(self) -> str | None:
        """The title of the track or station."""
        return self._track.get("title")

    @property
    def media_artist(self) -> str | None:
        """The artist."""
        return self._track.get("artist")

    @property
    def media_album_name(self) -> str | None:
        """The album."""
        return self._track.get("album")

    @property
    def media_channel(self) -> str | None:
        """The radio station, if the title is what it plays."""
        return self._track.get("station")

    @property
    def media_image_url(self) -> str | None:
        """Where the speaker has the cover."""
        return self._track.get("artwork_url")

    async def async_get_media_image(self) -> tuple[bytes | None, str | None]:
        """Load the cover from the speaker."""
        url = self.media_image_url
        # Speakers with older software name the original address.
        if url and not url.startswith("/"):
            return await super().async_get_media_image()
        return await self._picture(url)

    async def async_get_browse_image(
        self,
        media_content_type: str,
        media_content_id: str,
        media_image_id: str | None = None,
    ) -> tuple[bytes | None, str | None]:
        """Load a picture of something in the media browser from the speaker."""
        return await self._picture(media_image_id)

    async def _picture(self, url: str | None) -> tuple[bytes | None, str | None]:
        if url is None:
            return None, None
        try:
            return await self._speaker.picture(url)
        except (ConnectionFailed, SpeakerError, ValueError) as error:
            _LOGGER.debug("No picture: %s", error)
            return None, None

    def _thumbnail(
        self, content_type: str, content_id: str, url: str | None
    ) -> str | None:
        # Speakers with older software name the original address.
        if not url or not url.startswith("/"):
            return url
        return self.get_browse_image_url(content_type, content_id, url)

    @property
    def media_duration(self) -> int | None:
        """How long the track is, in seconds."""
        duration = self._track.get("duration_ms")
        return duration // 1000 if duration else None

    @property
    def media_position(self) -> int | None:
        """Where playback was at `media_position_updated_at`."""
        position = self.resource.get("position_ms")
        return None if position is None else position // 1000

    @property
    def media_position_updated_at(self) -> datetime | None:
        """When the speaker told the position. It reports only jumps."""
        if self.media_position is None:
            return None
        return self.coordinator.playback_at

    @property
    def _sources(self) -> dict[str, str]:
        """The ids of the sources by their names, which can repeat."""
        names: dict[str, str] = {}
        for source in self.coordinator.data["sources"]:
            name, number = source["name"], 1
            while name in names:
                number += 1
                name = f"{source['name']} ({number})"
            names[name] = source["id"]
        return names

    @property
    def source_list(self) -> list[str]:
        """The names of the sources."""
        return list(self._sources)

    @property
    def source(self) -> str | None:
        """The name of the active source."""
        active = self.resource.get("source")
        return next(
            (name for name, id_ in self._sources.items() if id_ == active), None
        )

    async def async_turn_on(self) -> None:
        """Wake the speaker."""
        await self._command(self._speaker.set_power(True))

    async def async_turn_off(self) -> None:
        """Put the speaker into standby."""
        await self._command(self._speaker.set_power(False))

    async def async_set_volume_level(self, volume: float) -> None:
        """Set the volume, from 0 to 1."""
        await self._set_volume(round(volume * 100))

    async def async_volume_up(self) -> None:
        """Go up to the next multiple of the step."""
        level = self.coordinator.data["volume"]["level"]
        await self._set_volume((level // VOLUME_STEP + 1) * VOLUME_STEP)

    async def async_volume_down(self) -> None:
        """Go down to the next multiple of the step."""
        level = self.coordinator.data["volume"]["level"]
        await self._set_volume(((level - 1) // VOLUME_STEP) * VOLUME_STEP)

    async def _set_volume(self, level: int) -> None:
        level = min(100, max(0, level))
        await self._command(self._speaker.change("volume", level=level))

    async def async_mute_volume(self, mute: bool) -> None:
        """Mute or unmute."""
        await self._command(self._speaker.change("volume", muted=mute))

    async def async_media_play(self) -> None:
        """Play."""
        await self._command(self._speaker.transport("play"))

    async def async_media_pause(self) -> None:
        """Pause."""
        await self._command(self._speaker.transport("pause"))

    async def async_media_stop(self) -> None:
        """Stop."""
        await self._command(self._speaker.transport("stop"))

    async def async_media_next_track(self) -> None:
        """Go to the next track."""
        await self._command(self._speaker.transport("next"))

    async def async_media_previous_track(self) -> None:
        """Go to the previous track."""
        await self._command(self._speaker.transport("previous"))

    async def async_media_seek(self, position: float) -> None:
        """Go to a position, in seconds."""
        await self._command(self._speaker.seek(round(position * 1000)))

    async def async_select_source(self, source: str) -> None:
        """Switch to a source by its name."""
        if (source_id := self._sources.get(source)) is None:
            raise _error("unknown_source", source=source)
        await self._command(self._speaker.activate_source(source_id))

    async def async_play_media(
        self, media_type: MediaType | str, media_id: str, **kwargs: Any
    ) -> None:
        """Play a preset, a source, or something found by browsing."""
        try:
            target = browse.Target.parse(media_type, media_id)
        except ValueError as error:
            raise _error("unknown_media") from error
        if target.preset is not None:
            await self._command(self._speaker.activate_preset(target.preset))
        elif target.item is not None:
            await self._command(self._speaker.play_item(target.source, target.item))
        elif not target.path:
            await self._command(self._speaker.activate_source(target.source))
        else:
            raise _error("unknown_media")

    async def async_browse_media(
        self,
        media_content_type: MediaType | str | None = None,
        media_content_id: str | None = None,
    ) -> BrowseMedia:
        """List presets and sources, or what a source has to offer."""
        data = self.coordinator.data
        if not media_content_id:
            return browse.root(data["presets"], data["sources"], self._thumbnail)
        try:
            target = browse.Target.parse(media_content_type, media_content_id)
        except ValueError as error:
            raise _error("unknown_media") from error
        if target.preset is not None:
            raise _error("unknown_media")
        items = await self._command(self._speaker.browse(target.source, target.path))
        return browse.container(
            target, items, self._source(target.source), self._thumbnail
        )

    async def async_search_media(self, query: SearchMediaQuery) -> SearchMedia:
        """Search the source that is being browsed, or all that can."""
        sources = [s for s in self.coordinator.data["sources"] if s["searchable"]]
        if query.media_content_id:
            try:
                target = browse.Target.parse(
                    query.media_content_type, query.media_content_id
                )
            except ValueError as error:
                raise _error("unknown_media") from error
            sources = [s for s in sources if s["id"] == target.source]
        results = await asyncio.gather(
            *(self._speaker.search(s["id"], query.search_query) for s in sources),
            return_exceptions=True,
        )
        found: list[BrowseMedia] = []
        failed: list[BaseException] = []
        for source, result in zip(sources, results, strict=True):
            if isinstance(result, BaseException):
                if not isinstance(result, ConnectionFailed | SpeakerError):
                    raise result
                failed.append(result)
            else:
                found.extend(
                    browse.item(source["id"], entry, self._thumbnail)
                    for entry in result
                )
        # One source without an answer does not spoil the others' results.
        if failed and len(failed) == len(sources):
            raise _error("command_failed", error=str(failed[0])) from failed[0]
        return SearchMedia(result=found)

    def _source(self, source_id: str) -> dict[str, Any]:
        for source in self.coordinator.data["sources"]:
            if source["id"] == source_id:
                return source
        raise _error("unknown_source", source=source_id)

    async def _command(self, request: Any) -> Any:
        return await self.coordinator.async_command(request)


def _error(key: str, **placeholders: str) -> HomeAssistantError:
    return HomeAssistantError(
        translation_domain=DOMAIN,
        translation_key=key,
        translation_placeholders=placeholders or None,
    )
