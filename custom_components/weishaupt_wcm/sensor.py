"""Sensoren."""

from __future__ import annotations

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity, SensorStateClass
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util

from .api import WcmError
from .const import DOMAIN, MT_FS
from .coordinator import BoundPoint, WcmConfigEntry, WcmCoordinator
from .datapoints import Kind, Scope
from .entity import WcmEntity, device_info_for
from .schedule import DAYS, ScheduleError, format_cycle, parse_day
from .select import is_ww_mode

# Programmschlüssel -> translation_key der Entität
SCHEDULE_TRANSLATION_KEYS = {
    "program_1": "heizprogramm_1",
    "program_2": "heizprogramm_2",
    "program_3": "heizprogramm_3",
    "dhw": "warmwasserprogramm",
    "circulation": "zirkulationsprogramm",
}
# Rohwert der Betriebsart (Infonummer 274), bei dem das Programm aktiv ist
HEATING_MODE_RAW = {"program_1": 11, "program_2": 12, "program_3": 13}
DHW_MODE_RAW = 11
STATE_NO_CYCLES = "off"


async def async_setup_entry(
    hass: HomeAssistant,
    entry: WcmConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    coordinator = entry.runtime_data
    entities: list[SensorEntity] = []
    for bound in coordinator.points:
        if not coordinator.is_present(bound):
            continue
        if bound.point.kind is Kind.SENSOR:
            entities.append(WcmSensor(coordinator, bound))
        elif bound.point.kind is Kind.ENUM:
            entities.append(WcmEnumSensor(coordinator, bound))
    for busk, programs in coordinator.schedule_programs.items():
        # Ein beliebiger Datenpunkt des Heizkreises liefert die Gerätezuordnung
        anchor = next(
            b for b in coordinator.points if b.point.scope is Scope.CIRCUIT and b.busk == busk
        )
        entities.extend(WcmScheduleSensor(coordinator, anchor, program) for program in programs)
    async_add_entities(entities)


class WcmSensor(WcmEntity, SensorEntity):
    def __init__(self, coordinator: WcmCoordinator, bound) -> None:
        super().__init__(coordinator, bound)
        point = bound.point
        self._attr_native_unit_of_measurement = point.unit
        if point.device_class:
            self._attr_device_class = SensorDeviceClass(point.device_class)
        if point.state_class:
            self._attr_state_class = SensorStateClass(point.state_class)
        # Ganzzahlige Werte (auch Stunden/Minuten) ohne Nachkommastellen anzeigen
        self._attr_suggested_display_precision = 1 if point.factor < 1 else 0

    @property
    def native_value(self) -> float | int | None:
        return self.scaled


class WcmEnumSensor(WcmEntity, SensorEntity):
    _attr_device_class = SensorDeviceClass.ENUM

    def __init__(self, coordinator: WcmCoordinator, bound) -> None:
        super().__init__(coordinator, bound)
        point = bound.point
        self._attr_options = list(point.options.values())
        if point.fallback:
            self._attr_options.append(point.fallback)

    @property
    def native_value(self) -> str | None:
        raw = self.raw
        if raw is None:
            return None
        point = self.bound.point
        return point.options.get(raw, point.fallback)


class WcmScheduleSensor(CoordinatorEntity[WcmCoordinator], SensorEntity):
    """Ein Zeitprogramm des Heizkreisreglers: Zustand = Schaltzeiten von heute, Woche in den Attributen."""

    _attr_has_entity_name = True
    _attr_icon = "mdi:calendar-clock"

    def __init__(self, coordinator: WcmCoordinator, anchor: BoundPoint, program: str) -> None:
        super().__init__(coordinator)
        self.busk = anchor.busk
        self.program = program
        self._attr_unique_id = (
            f"{coordinator.config_entry.entry_id}_{anchor.device_id}_zeitprogramm_{program}"
        )
        self._attr_translation_key = SCHEDULE_TRANSLATION_KEYS[program]
        self._attr_device_info = device_info_for(coordinator, anchor)
        self._anchor = anchor

    def _day(self, day: int) -> list[str] | None:
        cycles = self.coordinator.schedule_day(self.busk, self.program, day)
        return None if cycles is None else [format_cycle(c) for c in cycles]

    @property
    def native_value(self) -> str | None:
        today = self._day(dt_util.now().weekday())
        if today is None:
            return None
        return ", ".join(today) if today else STATE_NO_CYCLES

    @property
    def _active(self) -> bool | None:
        """Ob die Betriebsart des Heizkreises gerade dieses Programm gewählt hat (None = nicht erkennbar)."""
        mode = self.coordinator.value((MT_FS, self.busk, 274))
        if mode is None:
            return None
        ww = is_ww_mode(self.coordinator, self._anchor)
        if self.program in HEATING_MODE_RAW:
            return not ww and mode == HEATING_MODE_RAW[self.program]
        if self.program == "dhw":
            return mode == DHW_MODE_RAW if ww else None
        return None

    @property
    def extra_state_attributes(self) -> dict[str, list[str] | bool | None]:
        attributes: dict[str, list[str] | bool | None] = {
            name: self._day(index) for index, name in enumerate(DAYS)
        }
        active = self._active
        if active is not None:
            attributes["active"] = active
        return attributes

    async def async_set_schedule(self, days: list[str], cycles: list[str]) -> None:
        """Schaltzeiten für die genannten Wochentage setzen (Aktion weishaupt_wcm.set_schedule)."""
        try:
            parsed = parse_day(cycles)
        except ScheduleError as err:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key=err.code,
                translation_placeholders={"value": err.value},
            ) from err
        indexes = sorted({DAYS.index(day) for day in days})
        try:
            await self.coordinator.async_write_schedule(self.busk, self.program, indexes, parsed)
        except WcmError as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="write_failed",
                translation_placeholders={"error": str(err)},
            ) from err
