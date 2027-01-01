"""Tests von Einrichtung, Entitäten, Schreiben und Pause (WCM-COM simuliert)."""

from unittest.mock import patch

from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import device_registry as dr, entity_registry as er
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.weishaupt_wcm.api import ScanResult, WcmAuthError, WcmBusyError
from custom_components.weishaupt_wcm.const import DOMAIN
from custom_components.weishaupt_wcm.schedule import encode_cycle, info_number

VALUES = {
    (10, 0, 12): 40, (10, 0, 14): 540, (10, 0, 2): 410, (10, 0, 13): 400, (10, 0, 3101): 400,
    (10, 0, 325): 370, (10, 0, 2572): 85, (10, 0, 1): 0, (10, 0, 81): 1, (10, 0, 138): 37,
    (10, 0, 3158): 50, (10, 0, 3159): 191, (10, 0, 700): 284, (10, 0, 466): 0, (10, 0, 82): 1,
    (10, 0, 83): 0, (10, 0, 373): 0, (10, 0, 1497): 1, (10, 0, 1498): 0,
    (10, 0, 118): None, (10, 0, 3103): -2, (10, 0, 31): 250, (10, 0, 39): 750,
    (6, 1, 274): 11, (6, 1, 5): 210, (6, 1, 8): 170, (6, 1, 104): 0x40, (6, 1, 2585): 1,
    (6, 1, 17): None, (6, 1, 19): 550, (6, 1, 650): 400, (6, 1, 270): 120, (6, 1, 321): 1,
    (6, 1, 2586): 60, (6, 1, 4): 210, (6, 1, 2): 405,
}

EMPTY = encode_cycle(None)


def _program(busk: int, program: str, weekdays: list, weekend: list) -> dict:
    """Zeitprogramm wie am Gerät: drei Zyklen je Tag, nicht belegte sind leer (128/128)."""
    values = {}
    for day in range(7):
        cycles = weekdays if day < 5 else weekend
        for index in range(3):
            raw = encode_cycle(cycles[index]) if index < len(cycles) else EMPTY
            values[(6, busk, info_number(program, day, index))] = raw
    return values


# Heizprogramm 1 und 3 vorhanden; Heizprogramm 2, Warmwasser und Zirkulation antworten nicht
SCHEDULES = {
    **_program(1, "program_1", [(20, 46), (50, 58), (62, 86)], [(26, 86)]),
    **_program(1, "program_3", [(26, 32), (48, 88)], [(26, 86)]),
}

DATA = {
    "host": "192.168.1.50",
    "username": "wcm",
    "password": "x",
    "generators": [[0, 61491]],
    "circuits": [[1, 327]],
}


class FakeClient:
    def __init__(self) -> None:
        self.values = dict(VALUES)
        self.writes: list = []
        self.busy_next = 0
        self.read_calls = 0
        self.scan_error: Exception | None = None

    async def scan(self) -> ScanResult:
        if self.scan_error:
            raise self.scan_error
        return ScanResult(generators=[(0, 61491)], circuits=[(1, 327)])

    async def read(self, keys):
        self.read_calls += 1
        if self.busy_next:
            self.busy_next -= 1
            raise WcmBusyError("server is busy")
        return {k: self.values[k] for k in keys if k in self.values}

    async def write(self, key, raw) -> None:
        self.writes.append((key, raw))
        self.values[key] = raw


@pytest.fixture
def fake():
    client = FakeClient()
    with (
        patch("custom_components.weishaupt_wcm.WcmClient", return_value=client),
        patch("custom_components.weishaupt_wcm.config_flow.WcmClient", return_value=client),
        patch("custom_components.weishaupt_wcm.coordinator.WRITE_READBACK_DELAY", 0),
    ):
        yield client


async def _setup(hass: HomeAssistant) -> MockConfigEntry:
    entry = MockConfigEntry(domain=DOMAIN, unique_id="192.168.1.50", data=DATA)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


def _state(hass: HomeAssistant, entity_id: str) -> str:
    state = hass.states.get(entity_id)
    assert state is not None, entity_id
    return state.state


async def test_config_flow(hass: HomeAssistant, fake) -> None:
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    assert result["type"] is FlowResultType.FORM
    with patch("custom_components.weishaupt_wcm.async_setup_entry", return_value=True):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"host": "192.168.1.50", "username": "wcm", "password": "x"}
        )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"]["generators"] == [[0, 61491]]
    assert result["data"]["circuits"] == [[1, 327]]


async def test_config_flow_wrong_password(hass: HomeAssistant, fake) -> None:
    fake.scan_error = WcmAuthError("HTTP 401")
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"host": "192.168.1.50", "username": "wcm", "password": "falsch"}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "invalid_auth"}


async def test_entities(hass: HomeAssistant, fake) -> None:
    entry = await _setup(hass)
    ids = [e.entity_id for e in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)]

    assert _state(hass, "sensor.heat_generator_outdoor_temperature") == "4.0"
    assert _state(hass, "sensor.heat_generator_hot_water_temperature") == "54.0"
    assert _state(hass, "sensor.heat_generator_burner_starts") == "50000"
    assert _state(hass, "sensor.heat_generator_burner_operating_hours") == "19100"
    assert _state(hass, "sensor.heat_generator_p20_outdoor_sensor_correction") == "-2"
    assert _state(hass, "sensor.heat_generator_load") == "37"
    assert _state(hass, "binary_sensor.heat_generator_flame") == "on"
    assert _state(hass, "binary_sensor.heat_generator_fault") == "off"
    assert _state(hass, "sensor.heating_circuit_2_control_mode") == "weather"
    # Bit 0x40 in Infonummer 104 bei Buskennung 1 -> Warmwasser-Betriebsart
    assert _state(hass, "select.heating_circuit_2_hot_water_operating_mode") == "dhw_program"
    assert _state(hass, "number.heating_circuit_2_normal_room_temperature") == "21.0"
    assert _state(hass, "number.heating_circuit_2_hot_water_normal_setpoint") == "55.0"
    # Optionale Werte ohne Inhalt werden nicht angelegt, interne Werte nie
    assert hass.states.get("sensor.heat_generator_buffer_sensor") is None
    assert hass.states.get("sensor.heating_circuit_2_room_temperature") is None
    assert not any("status" in i for i in ids)


async def test_operating_phase_text(hass: HomeAssistant, fake) -> None:
    hass.config.language = "de"
    entry = await _setup(hass)
    entity_id = "sensor.warmeerzeuger_betriebsphase"
    state = hass.states.get(entity_id)
    assert state.state == "burner_off"
    assert state.attributes["device_class"] == "enum"
    assert state.attributes["rohwert"] == 0

    coordinator = entry.runtime_data
    # 6 = Brenner in Betrieb; nicht dokumentierte Werte landen auf "other", Rohwert bleibt lesbar
    for raw, expected in ((6, "burner_on"), (8, "postpurge"), (13, "other")):
        fake.values[(10, 0, 373)] = raw
        await coordinator.async_refresh()
        await hass.async_block_till_done()
        state = hass.states.get(entity_id)
        assert state.state == expected
        assert state.attributes["rohwert"] == raw


async def test_operating_phase_numeric_for_oil(hass: HomeAssistant, fake) -> None:
    """Für WTC-O ist keine geprüfte Zuordnung bekannt: Zahl bleibt Zahl."""
    fake.values[(10, 0, 373)] = 12
    entry = MockConfigEntry(domain=DOMAIN, unique_id="192.168.1.50", data={**DATA, "generators": [[0, 61490]]})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    state = hass.states.get("sensor.heat_generator_operating_phase")
    assert state.state == "12"
    assert "options" not in state.attributes


async def test_devices_and_no_deprecation(hass: HomeAssistant, fake, caplog) -> None:
    """Kessel und Heizkreis hängen am WCM-COM; keine Abkündigungsmeldung zu DeviceInfo."""
    entry = await _setup(hass)
    devices = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
    hub = next(d for d in devices if (DOMAIN, f"{entry.entry_id}_wcm") in d.identifiers)
    assert hub.model == "WCM-COM 1.0 home"
    assert hub.configuration_url == "http://192.168.1.50"
    children = [d for d in devices if d.id != hub.id]
    assert len(children) == 2
    assert all(d.via_device_id == hub.id for d in children)
    assert {d.model for d in children} == {"WTC-G", "WCM-FS"}
    reported = [r.getMessage() for r in caplog.records if r.name == "homeassistant.helpers.frame"]
    assert not [m for m in reported if "weishaupt_wcm" in m], reported


async def test_german_names(hass: HomeAssistant, fake) -> None:
    hass.config.language = "de"
    await _setup(hass)
    state = hass.states.get("sensor.warmeerzeuger_aussentemperatur")
    assert state is not None
    assert state.attributes["friendly_name"] == "Wärmeerzeuger Außentemperatur"
    assert hass.states.get("select.heizkreis_2_betriebsart_warmwasser") is not None


async def test_write_number_and_select(hass: HomeAssistant, fake) -> None:
    await _setup(hass)
    await hass.services.async_call(
        "number", "set_value",
        {"entity_id": "number.heating_circuit_2_normal_room_temperature", "value": 21.4},
        blocking=True,
    )
    assert fake.writes[-1] == ((6, 1, 5), 215)  # auf 0,5 °C gerundet
    assert _state(hass, "number.heating_circuit_2_normal_room_temperature") == "21.5"

    await hass.services.async_call(
        "select", "select_option",
        {"entity_id": "select.heating_circuit_2_hot_water_operating_mode", "option": "setback"},
        blocking=True,
    )
    assert fake.writes[-1] == ((6, 1, 274), 4)
    await hass.async_block_till_done()
    assert _state(hass, "select.heating_circuit_2_hot_water_operating_mode") == "setback"

    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            "number", "set_value",
            {"entity_id": "number.heating_circuit_2_normal_room_temperature", "value": 40},
            blocking=True,
        )
    assert fake.writes[-1] == ((6, 1, 274), 4)


async def test_pause_and_busy(hass: HomeAssistant, fake) -> None:
    entry = await _setup(hass)
    coordinator = entry.runtime_data

    await hass.services.async_call("switch", "turn_on", {"entity_id": "switch.wcm_com_pause_polling"}, blocking=True)
    assert coordinator.paused
    calls = fake.read_calls
    await coordinator.async_refresh()
    assert fake.read_calls == calls
    assert _state(hass, "select.heating_circuit_2_hot_water_operating_mode") == "unavailable"
    assert _state(hass, "sensor.heat_generator_outdoor_temperature") == "4.0"

    await hass.services.async_call("switch", "turn_off", {"entity_id": "switch.wcm_com_pause_polling"}, blocking=True)
    await hass.async_block_till_done()
    assert _state(hass, "select.heating_circuit_2_hot_water_operating_mode") == "dhw_program"

    # Ein einzelnes 'busy' wird überbrückt
    fake.busy_next = 1
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert coordinator.last_update_success
    assert _state(hass, "sensor.heat_generator_outdoor_temperature") == "4.0"

    # Dauerhaft belegt -> nicht verfügbar, danach wieder da
    fake.busy_next = 5
    for _ in range(3):
        await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert _state(hass, "sensor.heat_generator_outdoor_temperature") == "unavailable"
    fake.busy_next = 0
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert _state(hass, "sensor.heat_generator_outdoor_temperature") == "4.0"


async def test_unload(hass: HomeAssistant, fake) -> None:
    entry = await _setup(hass)
    assert await hass.config_entries.async_unload(entry.entry_id)


P1 = "sensor.heating_circuit_2_heating_program_1"
P3 = "sensor.heating_circuit_2_heating_program_3"
MONDAY = "2026-12-21 12:00:00+00:00"
SATURDAY = "2026-12-26 12:00:00+00:00"


async def test_schedule_sensors(hass: HomeAssistant, fake, freezer) -> None:
    freezer.move_to(MONDAY)
    fake.values.update(SCHEDULES)
    fake.values[(6, 1, 104)] = 0  # Heizkreis mit Heiz-Betriebsart, Programm 1 gewählt
    entry = await _setup(hass)

    state = hass.states.get(P1)
    assert state.state == "05:00-11:30, 12:30-14:30, 15:30-21:30"
    assert state.attributes["monday"] == ["05:00-11:30", "12:30-14:30", "15:30-21:30"]
    assert state.attributes["sunday"] == ["06:30-21:30"]
    assert state.attributes["active"] is True
    state = hass.states.get(P3)
    assert state.state == "06:30-08:00, 12:00-22:00"
    assert state.attributes["active"] is False
    # Programme ohne Antwort werden nicht angelegt
    assert hass.states.get("sensor.heating_circuit_2_heating_program_2") is None
    assert hass.states.get("sensor.heating_circuit_2_hot_water_program") is None
    assert entry.runtime_data.schedule_programs == {1: ["program_1", "program_3"]}

    # Am Samstag zeigt der Zustand den Samstag
    freezer.move_to(SATURDAY)
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert _state(hass, P1) == "06:30-21:30"


async def test_schedule_german_names(hass: HomeAssistant, fake) -> None:
    hass.config.language = "de"
    fake.values.update(SCHEDULES)
    await _setup(hass)
    state = hass.states.get("sensor.heizkreis_2_heizprogramm_3")
    assert state is not None
    assert state.attributes["friendly_name"] == "Heizkreis 2 Heizprogramm 3"
    # Warmwasser-Betriebsart (Bit 0x40): ob ein Heizprogramm aktiv ist, lässt sich nur verneinen
    assert state.attributes["active"] is False


async def test_set_schedule(hass: HomeAssistant, fake, freezer) -> None:
    freezer.move_to(MONDAY)
    fake.values.update(SCHEDULES)
    with patch("custom_components.weishaupt_wcm.coordinator.SCHEDULE_WRITE_PAUSE", 0):
        entry = await _setup(hass)
        fake.writes.clear()
        await hass.services.async_call(
            DOMAIN, "set_schedule",
            {"entity_id": P3, "days": ["monday", "tuesday"], "cycles": ["06:30-21:30"]},
            blocking=True,
        )
        await hass.async_block_till_done()
    on = encode_cycle((26, 86))
    # Je Tag nur die geänderten Zyklen, hinten beginnend: Zyklus 2 leeren, dann Zyklus 1 setzen
    assert fake.writes == [
        ((6, 1, 5649), EMPTY), ((6, 1, 5648), on),
        ((6, 1, 5665), EMPTY), ((6, 1, 5664), on),
    ]
    state = hass.states.get(P3)
    assert state.state == "06:30-21:30"
    assert state.attributes["tuesday"] == ["06:30-21:30"]
    assert state.attributes["wednesday"] == ["06:30-08:00", "12:00-22:00"]

    # Gleiche Zeiten noch einmal: nichts zu schreiben
    fake.writes.clear()
    await hass.services.async_call(
        DOMAIN, "set_schedule", {"entity_id": P3, "days": ["monday"], "cycles": ["06:30–21:30"]}, blocking=True
    )
    assert fake.writes == []

    # Leere Liste leert den Tag
    await hass.services.async_call(
        DOMAIN, "set_schedule", {"entity_id": P3, "days": "monday", "cycles": []}, blocking=True
    )
    await hass.async_block_till_done()
    assert fake.writes == [((6, 1, 5648), EMPTY)]
    assert _state(hass, P3) == "off"
    assert hass.states.get(P3).attributes["monday"] == []
    assert entry.runtime_data.last_update_success


async def test_set_schedule_reads_back_after_write(hass: HomeAssistant, fake, freezer) -> None:
    """Nach dem Schreiben wird das Programm frisch gelesen; der Regler hat das letzte Wort."""
    freezer.move_to(MONDAY)
    fake.values.update(SCHEDULES)
    entry = await _setup(hass)

    async def ignoring_write(key, raw) -> None:
        fake.writes.append((key, raw))  # Regler übernimmt den Wert nicht

    fake.write = ignoring_write
    with patch("custom_components.weishaupt_wcm.coordinator.SCHEDULE_WRITE_PAUSE", 0):
        await hass.services.async_call(
            DOMAIN, "set_schedule", {"entity_id": P3, "days": ["monday"], "cycles": ["06:30-21:30"]}, blocking=True
        )
        await hass.async_block_till_done()
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert _state(hass, P3) == "06:30-08:00, 12:00-22:00"


@pytest.mark.parametrize(
    ("days", "cycles"),
    [
        (["monday"], ["06:10-08:00"]),
        (["monday"], ["08:00-06:00"]),
        (["monday"], ["06:00-09:00", "08:00-10:00"]),
        (["monday"], ["01:00-02:00", "03:00-04:00", "05:00-06:00", "07:00-08:00"]),
    ],
)
async def test_set_schedule_rejects_invalid(hass: HomeAssistant, fake, days, cycles) -> None:
    fake.values.update(SCHEDULES)
    await _setup(hass)
    fake.writes.clear()
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            DOMAIN, "set_schedule", {"entity_id": P3, "days": days, "cycles": cycles}, blocking=True
        )
    assert fake.writes == []


async def test_set_schedule_wrong_entity_and_pause(hass: HomeAssistant, fake) -> None:
    fake.values.update(SCHEDULES)
    await _setup(hass)
    fake.writes.clear()
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            DOMAIN, "set_schedule",
            {"entity_id": "sensor.heat_generator_outdoor_temperature", "days": ["monday"], "cycles": []},
            blocking=True,
        )
    await hass.services.async_call("switch", "turn_on", {"entity_id": "switch.wcm_com_pause_polling"}, blocking=True)
    with pytest.raises(HomeAssistantError):
        await hass.services.async_call(
            DOMAIN, "set_schedule", {"entity_id": P3, "days": ["monday"], "cycles": []}, blocking=True
        )
    assert fake.writes == []


async def test_schedule_polled_rarely(hass: HomeAssistant, fake) -> None:
    fake.values.update(SCHEDULES)
    entry = await _setup(hass)
    coordinator = entry.runtime_data
    seen: list[int] = []
    original = fake.read

    async def counting_read(keys):
        seen.append(sum(1 for k in keys if k[2] >= 5136))
        return await original(keys)

    fake.read = counting_read
    for _ in range(31):
        await coordinator.async_refresh()
    # 2 Programme x 21 Werte, genau einmal in 31 Abfragen (jede 30.)
    assert sorted(seen)[-2:] == [0, 42]
    assert seen.count(42) == 1
