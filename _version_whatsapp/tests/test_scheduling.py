from datetime import datetime

from app.scheduling import derive_times, to_utc_naive
from tests.conftest import med


def test_every_8_hours():
    assert derive_times(med(frequency_hours=8)) == ["00:00", "08:00", "16:00"]


def test_every_12_hours():
    assert derive_times(med(frequency_hours=12)) == ["08:00", "20:00"]


def test_times_per_day_defaults():
    assert derive_times(med(frequency_hours=None, times_per_day=3)) == ["07:00", "13:00", "19:00"]


def test_explicit_times_win_and_are_normalized():
    assert derive_times(med(specific_times=["9:00", "21:30", "basura"])) == ["09:00", "21:30"]


def test_as_needed_has_no_schedule():
    assert derive_times(med(as_needed=True)) == []


def test_unknown_frequency_not_scheduled():
    assert derive_times(med(frequency_hours=None, times_per_day=None)) == []


def test_bogota_to_utc():
    # Bogotá es UTC-5 todo el año
    assert to_utc_naive(datetime(2026, 11, 27).date(), "08:00", "America/Bogota") == datetime(2026, 11, 27, 13, 0)
