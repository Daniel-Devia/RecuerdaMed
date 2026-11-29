from datetime import date, datetime

from app.scheduling import fmt_time, to_utc_naive


def test_bogota_to_utc():
    # Bogotá es UTC-5 todo el año
    assert to_utc_naive(date(2026, 11, 27), "08:00", "America/Bogota") == datetime(2026, 11, 27, 13, 0)


def test_fmt_time():
    assert fmt_time("00:00") == "12:00 am"
    assert fmt_time("08:05") == "8:05 am"
    assert fmt_time("12:30") == "12:30 pm"
    assert fmt_time("20:00") == "8:00 pm"
