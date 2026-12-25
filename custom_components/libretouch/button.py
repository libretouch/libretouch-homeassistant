"""Buttons for the presets and for Bluetooth pairing."""

from __future__ import annotations

from typing import Any

from homeassistant.components.button import ButtonEntity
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
    """Add the buttons."""
    coordinator = entry.runtime_data
    async_add_entities(
        [
            *(
                PresetButton(coordinator, p["slot"])
                for p in coordinator.data["presets"]
            ),
            PairingButton(coordinator),
        ]
    )


class PresetButton(LibretouchEntity, ButtonEntity):
    """Plays a preset, and wakes the speaker for it."""

    _attr_translation_key = "preset"

    def __init__(self, coordinator: LibretouchCoordinator, slot: int) -> None:
        """Belong to a slot, whatever is assigned to it."""
        super().__init__(coordinator, "presets", f"preset_{slot}")
        self._slot = slot
        self._attr_translation_placeholders = {"slot": str(slot)}

    @property
    def _preset(self) -> dict[str, Any]:
        return next((p for p in self.resource if p["slot"] == self._slot), {})

    @property
    def available(self) -> bool:
        """Whether something that can be played is assigned."""
        return super().available and self._preset.get("availability") == "available"

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """What is assigned."""
        return {"title": self._preset.get("title")}

    async def async_press(self) -> None:
        """Play the preset."""
        coordinator = self.coordinator
        await coordinator.async_command(coordinator.speaker.activate_preset(self._slot))


class PairingButton(LibretouchEntity, ButtonEntity):
    """Lets new Bluetooth devices pair for a minute."""

    _attr_translation_key = "bluetooth_pairing"
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, coordinator: LibretouchCoordinator) -> None:
        """Belong to the Bluetooth state."""
        super().__init__(coordinator, "bluetooth", "bluetooth_pairing")

    async def async_press(self) -> None:
        """Open the pairing window."""
        await self.coordinator.async_command(self.coordinator.speaker.open_pairing())
