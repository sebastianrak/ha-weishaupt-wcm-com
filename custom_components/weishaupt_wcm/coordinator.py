"""DataUpdateCoordinator für das WCM-COM."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import timedelta
import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import Key, WcmBusyError, WcmClient, WcmError
from .const import DOMAIN, SCHEDULE_POLL_EVERY, SLOW_POLL_EVERY
from .datapoints import DATAPOINTS, DataPoint, Scope
from .schedule import (
    CYCLES_PER_DAY,
    PROGRAMS,
    Cycle,
    day_keys,
    day_raw_values,
    decode_cycle,
    program_keys,
)

_LOGGER = logging.getLogger(__name__)

# So oft darf eine Abfrage scheitern bzw. ein Wert fehlen, bevor die Entitäten
# "nicht verfügbar" werden. Das WCM-COM liefert gelegentlich 'busy' oder Teilantworten.
MAX_FAILED_POLLS = 3
MAX_MISSING = 3
WRITE_READBACK_DELAY = 3.0
# Pause zwischen den Schreibtelegrammen eines Zeitprogramms (ein Telegramm je Zyklus)
SCHEDULE_WRITE_PAUSE = 1.0


@dataclass(frozen=True)
class BoundPoint:
    """Datenpunkt, gebunden an ein konkretes Gerät am Bus."""

    point: DataPoint
    busk: int

    @property
    def key(self) -> Key:
        return (self.point.module, self.busk, self.point.info)

    @property
    def device_id(self) -> str:
        prefix = "wg" if self.point.scope is Scope.GENERATOR else "hk"
        return f"{prefix}_{self.busk}"


def _applies(point: DataPoint, software: int | None) -> bool:
    if point.software is not None and software not in point.software:
        return False
    return point.not_software is None or software not in point.not_software


def bind_points(
    generators: list[int],
    circuits: list[int],
    generator_software: dict[int, int] | None = None,
) -> list[BoundPoint]:
    """Datenpunkte für alle gefundenen Geräte erzeugen."""
    software = generator_software or {}
    bound: list[BoundPoint] = []
    for point in DATAPOINTS:
        if point.scope is Scope.GENERATOR:
            busks = [b for b in generators if _applies(point, software.get(b))]
        else:
            busks = circuits
        bound.extend(BoundPoint(point, busk) for busk in busks)
    return bound


type WcmConfigEntry = ConfigEntry[WcmCoordinator]


class WcmCoordinator(DataUpdateCoordinator[dict[Key, int | None]]):
    """Fragt alle Werte gebündelt und nacheinander ab."""

    config_entry: WcmConfigEntry

    def __init__(
        self,
        hass: HomeAssistant,
        entry: WcmConfigEntry,
        client: WcmClient,
        points: list[BoundPoint],
        scan_interval: int,
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=timedelta(seconds=scan_interval),
        )
        self.client = client
        self.points = points
        self.paused = False
        self.hub_device_id: str | None = None
        self.present: set[Key] = set()
        # Heizkreis (Buskennung) -> Zeitprogramme, die beim ersten Abruf Werte geliefert haben
        self.schedule_programs: dict[int, list[str]] = {}
        # Zähler statt Schalter: ein Schreiben während einer laufenden Abfrage geht so nicht verloren
        self._schedule_requested = 0
        self._schedule_read = 0
        self._probed = False
        self._cycle = 0
        self._failed_polls = 0
        self._missing: dict[Key, int] = {}

    def value(self, key: Key) -> int | None:
        return (self.data or {}).get(key)

    def is_present(self, bound: BoundPoint) -> bool:
        """Optionale Punkte nur, wenn sie beim ersten Abruf einen Wert hatten."""
        return not bound.point.optional or bound.key in self.present

    def _keys_for_cycle(self) -> list[Key]:
        slow_cycle = self._cycle % SLOW_POLL_EVERY == 0
        keys: list[Key] = []
        for bound in self.points:
            if bound.point.optional and bound.key not in self.present:
                continue
            if bound.point.slow and not slow_cycle:
                continue
            if bound.key not in keys:
                keys.append(bound.key)
        if self._schedule_requested != self._schedule_read or self._cycle % SCHEDULE_POLL_EVERY == 0:
            keys.extend(self._schedule_keys())
        return keys

    @property
    def circuits(self) -> list[int]:
        """Buskennungen der Heizkreise, in der Reihenfolge der Datenpunkte."""
        busks: list[int] = []
        for bound in self.points:
            if bound.point.scope is Scope.CIRCUIT and bound.busk not in busks:
                busks.append(bound.busk)
        return busks

    def _schedule_keys(self) -> list[Key]:
        return [
            key
            for busk, programs in self.schedule_programs.items()
            for program in programs
            for key in program_keys(busk, program)
        ]

    def schedule_day(self, busk: int, program: str, day: int) -> list[Cycle] | None:
        """Belegte Zyklen eines Tages; None, solange nicht alle drei Werte gelesen sind."""
        data = self.data or {}
        cycles: list[Cycle] = []
        for key in day_keys(busk, program, day):
            raw = data.get(key)
            if raw is None:
                return None
            cycle = decode_cycle(raw)
            if cycle is not None:
                cycles.append(cycle)
        return sorted(cycles)

    async def _probe(self) -> dict[Key, int | None]:
        """Erster Abruf: Pflichtwerte und optionale Werte getrennt abfragen."""
        required: list[Key] = []
        optional: list[Key] = []
        for bound in self.points:
            target = optional if bound.point.optional else required
            if bound.key not in target:
                target.append(bound.key)
        values = await self.client.read(required) if required else {}
        if optional:
            opt_values = await self.client.read(optional)
            self.present = {k for k, v in opt_values.items() if v is not None}
            values.update({k: v for k, v in opt_values.items() if k in self.present})
        _LOGGER.debug(
            "Erster Abruf: %d Pflichtwerte, %d von %d optionalen Werten vorhanden",
            len(required),
            len(self.present),
            len(optional),
        )
        values.update(await self._probe_schedules())
        return values

    async def _probe_schedules(self) -> dict[Key, int | None]:
        """Vorhandene Zeitprogramme je Heizkreis ermitteln und einmal vollständig lesen.

        Zuerst nur der erste Wert jedes Programms: ein nicht vorhandenes Programm kostet so
        eine Adresse statt 21 (viele unbekannte Adressen beantwortet das WCM-COM gar nicht).
        """
        values: dict[Key, int | None] = {}
        self.schedule_programs = {}
        for busk in self.circuits:
            first = {program: program_keys(busk, program)[0] for program in PROGRAMS}
            answered = await self.client.read(list(first.values()))
            programs = [p for p, key in first.items() if answered.get(key) is not None]
            if not programs:
                continue
            self.schedule_programs[busk] = programs
            keys = [key for program in programs for key in program_keys(busk, program)]
            part = await self.client.read(keys)
            values.update({k: v for k, v in part.items() if v is not None})
        _LOGGER.debug("Zeitprogramme vorhanden: %s", self.schedule_programs)
        return values

    async def _async_update_data(self) -> dict[Key, int | None]:
        if self.paused and self.data is not None:
            return self.data

        try:
            if not self._probed:
                values = await self._probe()
                self._probed = True
                keys = list(values)
            else:
                requested = self._schedule_requested
                keys = self._keys_for_cycle()
                values = await self.client.read(keys)
                self._schedule_read = requested
        except WcmBusyError as err:
            self._failed_polls += 1
            if self.data is not None and self._failed_polls < MAX_FAILED_POLLS:
                _LOGGER.debug("WCM-COM belegt (%s), behalte letzte Werte", err)
                return self.data
            raise UpdateFailed(f"WCM-COM antwortet nicht verwertbar: {err}") from err
        except WcmError as err:
            self._failed_polls += 1
            raise UpdateFailed(f"Abfrage fehlgeschlagen: {err}") from err

        self._failed_polls = 0
        self._cycle += 1
        data = dict(self.data or {})
        for key in keys:
            if key in values:
                data[key] = values[key]
                self._missing[key] = 0
            else:
                self._missing[key] = self._missing.get(key, 0) + 1
                if self._missing[key] >= MAX_MISSING:
                    data[key] = None
        return data

    async def async_write(self, bound: BoundPoint, raw: int) -> None:
        """Wert schreiben und lokal übernehmen; danach frisch lesen."""
        if self.paused:
            raise WcmError("Abfrage ist pausiert, Schreiben gesperrt")
        await self.client.write(bound.key, raw)
        data = dict(self.data or {})
        data[bound.key] = raw
        self.async_set_updated_data(data)
        # Der Regler übernimmt den Wert nicht sofort; kurz warten, dann zurücklesen.
        self.config_entry.async_create_background_task(
            self.hass, self._delayed_refresh(), f"{DOMAIN}_refresh_after_write"
        )

    async def _delayed_refresh(self) -> None:
        await asyncio.sleep(WRITE_READBACK_DELAY)
        await self.async_request_refresh()

    async def async_write_schedule(
        self, busk: int, program: str, days: list[int], cycles: list[Cycle]
    ) -> None:
        """Schaltzeiten für die genannten Tage schreiben (ein Telegramm je geändertem Zyklus)."""
        if self.paused:
            raise WcmError("Abfrage ist pausiert, Schreiben gesperrt")
        raws = day_raw_values(cycles)
        written: dict[Key, int | None] = {}
        try:
            for day in days:
                keys = day_keys(busk, program, day)
                # Rückwärts schreiben: erst hintere Zyklen leeren bzw. setzen, dann den ersten
                for index in reversed(range(CYCLES_PER_DAY)):
                    key, raw = keys[index], raws[index]
                    if self.value(key) == raw:
                        continue
                    if written:
                        await asyncio.sleep(SCHEDULE_WRITE_PAUSE)
                    await self.client.write(key, raw)
                    written[key] = raw
        finally:
            # Auch nach einem Abbruch den geschriebenen Teil zeigen und frisch zurücklesen
            if written:
                self._schedule_requested += 1
                self.async_set_updated_data({**(self.data or {}), **written})
                self.config_entry.async_create_background_task(
                    self.hass, self._delayed_refresh(), f"{DOMAIN}_refresh_after_write"
                )
