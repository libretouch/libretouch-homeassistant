"""Settings of the speaker that are numbers."""

from __future__ import annotations

from dataclasses import dataclass

from homeassistant.components.number import (
    NumberEntity,
    NumberEntityDescription,
    NumberMode,
)
from homeassistant.const import PERCENTAGE, EntityCategory, UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import LibretouchConfigEntry, LibretouchCoordinator
from .entity import LibretouchEntity

PARALLEL_UPDATES = 0


@dataclass(frozen=True, kw_only=True)
class LibretouchNumberDescription(NumberEntityDescription):
    """A number and where the API has it."""

    resource: str
    field: str
    # How much of the API's unit makes one of ours.
    factor: int = 1


NUMBERS = (
    LibretouchNumberDescription(
        key="bass",
        resource="sound",
        field="bass",
        native_min_value=-9,
        native_max_value=0,
        mode=NumberMode.SLIDER,
    ),
    LibretouchNumberDescription(
        key="standby_after",
        resource="power",
        field="standby_after_s",
        factor=60,
        native_min_value=0,
        native_max_value=1440,
        native_unit_of_measurement=UnitOfTime.MINUTES,
        mode=NumberMode.BOX,
    ),
    LibretouchNumberDescription(
        key="night_brightness",
        resource="night",
        field="brightness",
        native_min_value=1,
        native_max_value=100,
        native_unit_of_measurement=PERCENTAGE,
        mode=NumberMode.SLIDER,
    ),
    LibretouchNumberDescription(
        key="night_volume",
        resource="night",
        field="volume",
        native_min_value=10,
        native_max_value=100,
        native_unit_of_measurement=PERCENTAGE,
        mode=NumberMode.SLIDER,
    ),
    LibretouchNumberDescription(
        key="night_fade",
        resource="night",
        field="fade_min",
        native_min_value=1,
        native_max_value=60,
        native_unit_of_measurement=UnitOfTime.MINUTES,
        mode=NumberMode.BOX,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: LibretouchConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the numbers."""
    async_add_entities(
        LibretouchNumber(entry.runtime_data, description) for description in NUMBERS
    )


class LibretouchNumber(LibretouchEntity, NumberEntity):
    """A setting."""

    entity_description: LibretouchNumberDescription
    _attr_entity_category = EntityCategory.CONFIG
    _attr_native_step = 1

    def __init__(
        self,
        coordinator: LibretouchCoordinator,
        description: LibretouchNumberDescription,
    ) -> None:
        """Belong to a field of a resource."""
        super().__init__(coordinator, description.resource, description.key)
        self.entity_description = description
        self._attr_translation_key = description.key

    @property
    def native_value(self) -> float:
        """The setting."""
        description = self.entity_description
        return self.resource[description.field] / description.factor

    async def async_set_native_value(self, value: float) -> None:
        """Change the setting."""
        description = self.entity_description
        change = {description.field: round(value) * description.factor}
        await self.coordinator.async_command(
            self.coordinator.speaker.change(description.resource, **change)
        )
