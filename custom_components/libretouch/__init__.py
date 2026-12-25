"""Home Assistant integration for libretouch speakers."""

from __future__ import annotations

from homeassistant.const import CONF_HOST, CONF_PORT, CONF_TOKEN, Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import ConnectionFailed, Speaker, SpeakerError
from .const import CONF_CLIENT_ID, CONF_FINGERPRINT, LOGGER
from .coordinator import LibretouchConfigEntry, LibretouchCoordinator

PLATFORMS = [
    Platform.BUTTON,
    Platform.MEDIA_PLAYER,
    Platform.NUMBER,
    Platform.SWITCH,
    Platform.TIME,
]


def _speaker(hass: HomeAssistant, entry: LibretouchConfigEntry) -> Speaker:
    return Speaker(
        async_get_clientsession(hass),
        entry.data[CONF_HOST],
        entry.data[CONF_PORT],
        entry.data[CONF_FINGERPRINT],
        entry.data[CONF_TOKEN],
    )


async def async_setup_entry(hass: HomeAssistant, entry: LibretouchConfigEntry) -> bool:
    """Connect to a speaker."""
    coordinator = LibretouchCoordinator(hass, entry, _speaker(hass, entry))
    await coordinator.async_start()
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: LibretouchConfigEntry) -> bool:
    """Disconnect; the task that follows the speaker ends with the entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_entry(hass: HomeAssistant, entry: LibretouchConfigEntry) -> None:
    """Give up the access to the speaker, if it can be reached."""
    try:
        await _speaker(hass, entry).revoke(entry.data[CONF_CLIENT_ID])
    except (ConnectionFailed, SpeakerError) as error:
        LOGGER.warning(
            "%s still lists Home Assistant as a client; remove it in the "
            "speaker's browser app (%s)",
            entry.title,
            error,
        )
