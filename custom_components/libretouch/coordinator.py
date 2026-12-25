"""Keeps the state of a speaker current over its event stream."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable
import random
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import (
    ConfigEntryAuthFailed,
    ConfigEntryNotReady,
    HomeAssistantError,
)
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator
from homeassistant.util import dt as dt_util

from .api import AuthenticationError, ConnectionFailed, Speaker, SpeakerError
from .const import DOMAIN, LOGGER

type LibretouchConfigEntry = ConfigEntry[LibretouchCoordinator]

# Without these there is nothing to show. The speaker leaves a resource out
# while the program behind it is not running.
REQUIRED = {"device", "power", "playback", "volume", "sources", "presets"}
SETUP_TIMEOUT = 15
RETRY_MIN = 1
RETRY_MAX = 60


class LibretouchCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """The resources of a speaker, by name, as the API represents them."""

    config_entry: LibretouchConfigEntry

    def __init__(
        self, hass: HomeAssistant, entry: LibretouchConfigEntry, speaker: Speaker
    ) -> None:
        """Start without any state; `async_start` gets it."""
        super().__init__(hass, LOGGER, config_entry=entry, name=entry.title)
        self.speaker = speaker
        self.data = {}
        # When the playback resource arrived, which its position refers to.
        self.playback_at = dt_util.utcnow()
        self._complete = asyncio.Event()

    async def async_start(self) -> None:
        """Follow the speaker, and wait until its state is known."""
        try:
            # Any resource that needs the token.
            await self.speaker.request("GET", "/power")
        except AuthenticationError as error:
            raise ConfigEntryAuthFailed(
                translation_domain=DOMAIN, translation_key="not_enrolled"
            ) from error
        except (ConnectionFailed, SpeakerError) as error:
            raise ConfigEntryNotReady(str(error)) from error
        self.config_entry.async_create_background_task(
            self.hass, self._follow(), f"{DOMAIN} events of {self.name}"
        )
        try:
            async with asyncio.timeout(SETUP_TIMEOUT):
                await self._complete.wait()
        except TimeoutError as error:
            missing = ", ".join(sorted(REQUIRED - self.data.keys()))
            raise ConfigEntryNotReady(f"no state of {missing}") from error

    async def _follow(self) -> None:
        """Read the event stream, again and again."""
        delay = RETRY_MIN
        while True:
            try:
                async for name, value in self.speaker.events():
                    delay = RETRY_MIN
                    self._received(name, value)
                raise ConnectionFailed("the speaker closed the connection")
            except AuthenticationError as error:
                self.async_set_update_error(error)
                self.config_entry.async_start_reauth(self.hass)
                return
            except (ConnectionFailed, SpeakerError) as error:
                self.async_set_update_error(error)
            await asyncio.sleep(delay + random.random())
            delay = min(delay * 2, RETRY_MAX)

    def _received(self, name: str, value: Any) -> None:
        if name == "ping":
            # Only news if the connection was gone.
            if not self.last_update_success:
                self.async_set_updated_data(self.data)
            return
        if name == "playback":
            self.playback_at = dt_util.utcnow()
        self.async_set_updated_data({**self.data, name: value})
        if self.data.keys() >= REQUIRED:
            self._complete.set()

    async def async_command[T](self, command: Awaitable[T]) -> T:
        """Run a request on behalf of a user, who gets to see why it failed."""
        try:
            return await command
        except AuthenticationError as error:
            self.config_entry.async_start_reauth(self.hass)
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="not_enrolled"
            ) from error
        except (ConnectionFailed, SpeakerError) as error:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="command_failed",
                translation_placeholders={"error": str(error)},
            ) from error
