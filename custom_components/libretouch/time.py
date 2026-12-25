"""When night mode begins and ends."""

from __future__ import annotations

from datetime import time

from homeassistant.components.time import TimeEntity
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
    """Add the times."""
    async_add_entities(
        NightTime(entry.runtime_data, field) for field in ("start", "end")
    )


class NightTime(LibretouchEntity, TimeEntity):
    """When the speaker begins to fade into or out of night mode."""

    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, coordinator: LibretouchCoordinator, field: str) -> None:
        """Belong to the beginning or the end."""
        super().__init__(coordinator, "night", f"night_{field}")
        self._field = field
        self._attr_translation_key = f"night_{field}"

    @property
    def native_value(self) -> time:
        """The time, in the speaker's time zone."""
        return time.fromisoformat(self.resource[self._field])

    async def async_set_value(self, value: time) -> None:
        """Change the time, which is meant in the time zone here."""
        change = {self._field: value.strftime("%H:%M")}
        await self.coordinator.async_command(
            self.coordinator.speaker.change(
                "night", time_zone=self.hass.config.time_zone, **change
            )
        )
