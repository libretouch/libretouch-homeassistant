"""Fixtures."""

from collections.abc import AsyncIterator, Callable
from unittest.mock import patch

from homeassistant.core import HomeAssistant
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.libretouch.const import DOMAIN

from .speaker import FakeSpeaker


@pytest.fixture(autouse=True)
def _custom_integrations(enable_custom_integrations: None) -> None:
    """Let Home Assistant find the integration."""


@pytest.fixture(autouse=True)
def _impatient():
    """Do not wait as long as with a real speaker."""
    with (
        patch("custom_components.libretouch.config_flow.POLL_INTERVAL", 0.01),
        patch("custom_components.libretouch.coordinator.RETRY_MIN", 0.01),
        patch("custom_components.libretouch.coordinator.random.random", return_value=0),
    ):
        yield


@pytest.fixture
async def speaker(socket_enabled: None, tmp_path) -> AsyncIterator[FakeSpeaker]:
    """Run a speaker."""
    speaker = FakeSpeaker(tmp_path)
    await speaker.start()
    yield speaker
    await speaker.stop()


@pytest.fixture
def entry(hass: HomeAssistant, speaker: FakeSpeaker) -> MockConfigEntry:
    """Know the speaker already, without being connected to it."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Kitchen",
        unique_id=speaker.fingerprint,
        data={
            "host": "127.0.0.1",
            "port": speaker.port,
            "fingerprint": speaker.fingerprint,
            "token": "token-0",
            "client_id": "c0",
        },
    )
    entry.add_to_hass(hass)
    return entry


@pytest.fixture
async def connected(hass: HomeAssistant, entry: MockConfigEntry) -> MockConfigEntry:
    """Be connected to the speaker."""
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


@pytest.fixture
def until(hass: HomeAssistant) -> Callable:
    """Wait for something that depends on the network."""
    import asyncio

    async def until(condition: Callable[[], bool]) -> None:
        async with asyncio.timeout(5):
            while not condition():
                await asyncio.sleep(0.01)
                await hass.async_block_till_done()

    return until
