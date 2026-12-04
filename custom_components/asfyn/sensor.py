"""Sensors for the latest day and the month so far.

These are for display. The Energy dashboard should use the long-term
statistics the coordinator imports, which are dated to the right day.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
)
from homeassistant.const import UnitOfEnergy, UnitOfVolume
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .api import UNIT_ENERGY, UNIT_VOLUME, Reading
from .const import DOMAIN
from .coordinator import AsFynConfigEntry, AsFynCoordinator


@dataclass(frozen=True, kw_only=True)
class AsFynSensorDescription(SensorEntityDescription):
    api_unit: str
    value_fn: Callable[[list[Reading]], float | date | None]
    # "month": the current month's readings; "window": the last 30 real days.
    source: str = "month"


def _latest(readings: list[Reading]) -> Reading | None:
    return readings[-1] if readings else None


def _latest_value(readings: list[Reading]) -> float | None:
    latest = _latest(readings)
    return latest.value if latest else None


def _month_total(readings: list[Reading]) -> float | None:
    return round(sum(r.value for r in readings), 3) if readings else None


def _latest_day(readings: list[Reading]) -> date | None:
    latest = _latest(readings)
    return latest.day if latest else None


def _avg(readings: list[Reading]) -> float | None:
    return round(sum(r.value for r in readings) / len(readings), 3) if readings else None


def _min(readings: list[Reading]) -> float | None:
    return round(min(r.value for r in readings), 3) if readings else None


def _max(readings: list[Reading]) -> float | None:
    return round(max(r.value for r in readings), 3) if readings else None


SENSORS = (
    AsFynSensorDescription(
        key="energy_latest_day",
        translation_key="energy_latest_day",
        api_unit=UNIT_ENERGY,
        device_class=SensorDeviceClass.ENERGY,
        native_unit_of_measurement=UnitOfEnergy.GIGA_JOULE,
        suggested_display_precision=2,
        value_fn=_latest_value,
    ),
    AsFynSensorDescription(
        key="energy_month",
        translation_key="energy_month",
        api_unit=UNIT_ENERGY,
        device_class=SensorDeviceClass.ENERGY,
        native_unit_of_measurement=UnitOfEnergy.GIGA_JOULE,
        suggested_display_precision=2,
        value_fn=_month_total,
    ),
    AsFynSensorDescription(
        key="volume_latest_day",
        translation_key="volume_latest_day",
        api_unit=UNIT_VOLUME,
        device_class=SensorDeviceClass.VOLUME,
        native_unit_of_measurement=UnitOfVolume.CUBIC_METERS,
        suggested_display_precision=2,
        value_fn=_latest_value,
    ),
    AsFynSensorDescription(
        key="volume_month",
        translation_key="volume_month",
        api_unit=UNIT_VOLUME,
        device_class=SensorDeviceClass.VOLUME,
        native_unit_of_measurement=UnitOfVolume.CUBIC_METERS,
        suggested_display_precision=2,
        value_fn=_month_total,
    ),
    AsFynSensorDescription(
        key="energy_avg_30d",
        translation_key="energy_avg_30d",
        api_unit=UNIT_ENERGY,
        source="window",
        device_class=SensorDeviceClass.ENERGY,
        native_unit_of_measurement=UnitOfEnergy.GIGA_JOULE,
        suggested_display_precision=2,
        value_fn=_avg,
    ),
    AsFynSensorDescription(
        key="energy_min_30d",
        translation_key="energy_min_30d",
        api_unit=UNIT_ENERGY,
        source="window",
        device_class=SensorDeviceClass.ENERGY,
        native_unit_of_measurement=UnitOfEnergy.GIGA_JOULE,
        suggested_display_precision=2,
        value_fn=_min,
    ),
    AsFynSensorDescription(
        key="energy_max_30d",
        translation_key="energy_max_30d",
        api_unit=UNIT_ENERGY,
        source="window",
        device_class=SensorDeviceClass.ENERGY,
        native_unit_of_measurement=UnitOfEnergy.GIGA_JOULE,
        suggested_display_precision=2,
        value_fn=_max,
    ),
    AsFynSensorDescription(
        key="latest_reading",
        translation_key="latest_reading",
        api_unit=UNIT_ENERGY,
        device_class=SensorDeviceClass.DATE,
        value_fn=_latest_day,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: AsFynConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    coordinator = entry.runtime_data
    async_add_entities(AsFynSensor(coordinator, d) for d in SENSORS)


class AsFynSensor(CoordinatorEntity[AsFynCoordinator], SensorEntity):
    _attr_has_entity_name = True
    entity_description: AsFynSensorDescription

    def __init__(
        self, coordinator: AsFynCoordinator, description: AsFynSensorDescription
    ) -> None:
        super().__init__(coordinator)
        self.entity_description = description
        self._attr_unique_id = f"{coordinator.installation}_{description.key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, coordinator.installation)},
            name=f"District heating {coordinator.config_entry.title}",
            manufacturer="asfyn.dk",
            model="Heat meter",
            serial_number=coordinator.installation,
        )

    @property
    def native_value(self) -> float | date | None:
        data = self.coordinator.data
        source = data.window if self.entity_description.source == "window" else data.readings
        readings = source.get(self.entity_description.api_unit, [])
        return self.entity_description.value_fn(readings)

    @property
    def extra_state_attributes(self) -> dict[str, str] | None:
        if self.entity_description.key not in ("energy_latest_day", "volume_latest_day"):
            return None
        readings = self.coordinator.data.readings.get(self.entity_description.api_unit, [])
        latest = _latest(readings)
        if latest is None:
            return None
        return {"date": latest.day.isoformat(), "estimated": str(latest.estimated).lower()}
