"""The switch for night mode."""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import LibretouchConfigEntry, LibretouchCoordinator
from .entity import LibretouchEntity

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: LibretouchConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the switch."""
    async_add_entities([NightModeSwitch(entry.runtime_data)])


class NightModeSwitch(LibretouchEntity, SwitchEntity):
    """Whether the speaker is darker and quieter at night."""

    _attr_translation_key = "night_mode"
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, coordinator: LibretouchCoordinator) -> None:
        """Belong to night mode."""
        super().__init__(coordinator, "night", "night_mode")

    @property
    def is_on(self) -> bool:
        """Whether night mode is used at all, not whether it is night."""
        return self.resource["enabled"]

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Use night mode, with times of the time zone here."""
        await self._change(enabled=True, time_zone=self.hass.config.time_zone)

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Do not use night mode."""
        await self._change(enabled=False)

    async def _change(self, **values: Any) -> None:
        await self.coordinator.async_command(
            self.coordinator.speaker.change("night", **values)
        )
