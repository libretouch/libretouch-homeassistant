"""What all entities of a speaker have in common."""

from __future__ import annotations

from typing import Any

from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import CONF_FINGERPRINT, DOMAIN, MANUFACTURER
from .coordinator import LibretouchCoordinator


class LibretouchEntity(CoordinatorEntity[LibretouchCoordinator]):
    """An entity that shows one resource of the speaker, or part of it."""

    _attr_has_entity_name = True

    def __init__(
        self, coordinator: LibretouchCoordinator, resource: str, key: str
    ) -> None:
        """Derive the identity from the speaker's, which is its certificate."""
        super().__init__(coordinator)
        self._resource = resource
        fingerprint = coordinator.config_entry.data[CONF_FINGERPRINT]
        device = coordinator.data["device"]
        self._attr_unique_id = f"{fingerprint}_{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, fingerprint)},
            manufacturer=MANUFACTURER,
            model=device.get("product"),
            model_id=device.get("variant"),
            name=coordinator.speaker.display_name(device),
            sw_version=device.get("version"),
            configuration_url=str(coordinator.speaker.url),
        )

    @property
    def available(self) -> bool:
        """Whether the speaker has told the state."""
        return super().available and self._resource in self.coordinator.data

    @property
    def resource(self) -> Any:
        """The resource as the API represents it."""
        return self.coordinator.data[self._resource]
