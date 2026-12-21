"""Zeitprogramme des Heizkreisreglers (Heizprogramm 1–3, Warmwasser, Zirkulation).

Quelle: Form_Heizkreis_Zeitprogramm.js / Form_Hk_Zeit.xml der Weboberfläche.

Je Programm, Wochentag und Zyklus gibt es eine Infonummer (Modul 6):

    Infonummer = 5136 + Programm-Offset + 16 * Wochentag (0 = Montag) + Zyklus (0–2)

Der Wert enthält zwei Zeiten in Viertelstunden: High-Byte = Einschaltzeit,
Low-Byte = Ausschaltzeit. 128 in beiden Bytes bedeutet "Zyklus leer".

Diese Datei hat keine Home-Assistant-Abhängigkeit und lässt sich separat testen.
"""

from __future__ import annotations

from .api import Key
from .const import MT_FS

type Cycle = tuple[int, int]  # (Ein, Aus) in Viertelstunden seit Mitternacht

INFO_BASE = 5136
DAY_STEP = 16
CYCLES_PER_DAY = 3
EMPTY = 128
MAX_QUARTER = 96  # 24:00

# Programmschlüssel -> Offset der Infonummer
PROGRAMS: dict[str, int] = {
    "program_1": 0,
    "program_2": 256,
    "program_3": 512,
    "dhw": 768,
    "circulation": 1536,
}

DAYS: tuple[str, ...] = (
    "monday",
    "tuesday",
    "wednesday",
    "thursday",
    "friday",
    "saturday",
    "sunday",
)


class ScheduleError(ValueError):
    """Ungültige Schaltzeiten; `code` ist zugleich der Übersetzungsschlüssel."""

    def __init__(self, code: str, value: str = "") -> None:
        super().__init__(f"{code}: {value}" if value else code)
        self.code = code
        self.value = value


def info_number(program: str, day: int, cycle: int) -> int:
    return INFO_BASE + PROGRAMS[program] + DAY_STEP * day + cycle


def day_keys(busk: int, program: str, day: int) -> list[Key]:
    return [(MT_FS, busk, info_number(program, day, c)) for c in range(CYCLES_PER_DAY)]


def program_keys(busk: int, program: str) -> list[Key]:
    return [key for day in range(len(DAYS)) for key in day_keys(busk, program, day)]


def decode_cycle(raw: int | None) -> Cycle | None:
    """Rohwert (vorzeichenbehaftete 16-Bit-Zahl) in (Ein, Aus); None = leer oder unplausibel."""
    if raw is None:
        return None
    value = raw & 0xFFFF
    on, off = value >> 8, value & 0xFF
    if on > MAX_QUARTER or off > MAX_QUARTER:
        return None
    return on, off


def encode_cycle(cycle: Cycle | None) -> int:
    """(Ein, Aus) in den Rohwert wandeln, wie ihn WcmClient.write() erwartet."""
    on, off = (EMPTY, EMPTY) if cycle is None else cycle
    value = (on << 8) | off
    return value - 0x10000 if value >= 0x8000 else value


def format_quarter(quarter: int) -> str:
    return f"{quarter // 4:02d}:{quarter % 4 * 15:02d}"


def format_cycle(cycle: Cycle) -> str:
    return f"{format_quarter(cycle[0])}-{format_quarter(cycle[1])}"


def parse_time(text: str) -> int:
    """'HH:MM' im 15-Minuten-Raster in Viertelstunden wandeln (24:00 erlaubt)."""
    parts = text.strip().split(":")
    if len(parts) != 2 or not all(p.isdigit() and len(p) <= 2 for p in parts):
        raise ScheduleError("schedule_invalid_time", text)
    hour, minute = int(parts[0]), int(parts[1])
    if minute % 15 or minute > 59 or hour > 24 or (hour == 24 and minute):
        raise ScheduleError("schedule_invalid_time", text)
    return hour * 4 + minute // 15


def parse_cycle(text: str) -> Cycle:
    """'HH:MM-HH:MM' (auch mit Halbgeviertstrich) in (Ein, Aus) wandeln."""
    normalized = text.replace("–", "-").replace("—", "-")
    parts = normalized.split("-")
    if len(parts) != 2:
        raise ScheduleError("schedule_invalid_cycle", text)
    on, off = parse_time(parts[0]), parse_time(parts[1])
    if on >= off:
        raise ScheduleError("schedule_invalid_cycle", text)
    return on, off


def parse_day(cycles: list[str]) -> list[Cycle]:
    """Zyklen eines Tages prüfen und nach Einschaltzeit sortieren (höchstens drei, ohne Überlappung)."""
    if len(cycles) > CYCLES_PER_DAY:
        raise ScheduleError("schedule_too_many_cycles", str(len(cycles)))
    parsed = sorted(parse_cycle(text) for text in cycles)
    for previous, current in zip(parsed, parsed[1:], strict=False):
        if current[0] < previous[1]:
            raise ScheduleError(
                "schedule_overlap", f"{format_cycle(previous)}, {format_cycle(current)}"
            )
    return parsed


def day_raw_values(cycles: list[Cycle]) -> list[int]:
    """Rohwerte für die drei Zyklen eines Tages; nicht belegte Zyklen werden geleert."""
    padded: list[Cycle | None] = [*cycles, *([None] * (CYCLES_PER_DAY - len(cycles)))]
    return [encode_cycle(cycle) for cycle in padded]
