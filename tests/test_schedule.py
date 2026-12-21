"""Tests der Zeitprogramm-Kodierung (ohne Home Assistant)."""

import pytest

from custom_components.weishaupt_wcm import api, schedule


def test_info_numbers() -> None:
    # Werte aus Form_Heizkreis_Zeitprogramm.js
    assert schedule.info_number("program_1", 0, 0) == 5136
    assert schedule.info_number("program_1", 1, 2) == 5154
    assert schedule.info_number("program_1", 6, 2) == 5234
    assert schedule.info_number("program_2", 0, 0) == 5392
    assert schedule.info_number("program_3", 4, 1) == 5713
    assert schedule.info_number("dhw", 0, 0) == 5136 + 768
    assert schedule.info_number("circulation", 0, 0) == 5136 + 1536
    assert len(schedule.program_keys(1, "program_1")) == 21
    assert schedule.day_keys(1, "program_3", 0) == [(6, 1, 5648), (6, 1, 5649), (6, 1, 5650)]


def test_decode_matches_device_bytes() -> None:
    # Am Gerät gelesen: [6,1,1,5200,0,0,46,20] = 05:00-11:30, [.., 128,128] = leer
    assert schedule.decode_cycle(api.decode(46, 20)) == (20, 46)
    assert schedule.format_cycle((20, 46)) == "05:00-11:30"
    assert schedule.decode_cycle(api.decode(128, 128)) is None
    assert schedule.decode_cycle(None) is None
    assert schedule.format_cycle((26, 96)) == "06:30-24:00"


def test_encode_roundtrip_through_client_encoding() -> None:
    raw = schedule.encode_cycle((26, 86))
    assert api.encode(raw) == (86, 26)  # Low = Aus, High = Ein
    empty = schedule.encode_cycle(None)
    assert api.encode(empty) == (128, 128)
    assert schedule.day_raw_values([(26, 86)]) == [raw, empty, empty]


def test_parse_day_sorts_and_validates() -> None:
    assert schedule.parse_day(["15:30-21:30", "05:00–11:30"]) == [(20, 46), (62, 86)]
    assert schedule.parse_day([]) == []
    assert schedule.parse_day(["00:00-24:00"]) == [(0, 96)]
    # aneinandergrenzende Zyklen sind erlaubt
    assert schedule.parse_day(["06:00-08:00", "08:00-10:00"]) == [(24, 32), (32, 40)]


@pytest.mark.parametrize(
    ("cycles", "code"),
    [
        (["06:10-08:00"], "schedule_invalid_time"),
        (["25:00-26:00"], "schedule_invalid_time"),
        (["24:15-24:30"], "schedule_invalid_time"),
        (["abc"], "schedule_invalid_cycle"),
        (["08:00-06:00"], "schedule_invalid_cycle"),
        (["08:00-08:00"], "schedule_invalid_cycle"),
        (["06:00-09:00", "08:00-10:00"], "schedule_overlap"),
        (["01:00-02:00", "03:00-04:00", "05:00-06:00", "07:00-08:00"], "schedule_too_many_cycles"),
    ],
)
def test_parse_day_rejects(cycles: list[str], code: str) -> None:
    with pytest.raises(schedule.ScheduleError) as err:
        schedule.parse_day(cycles)
    assert err.value.code == code
