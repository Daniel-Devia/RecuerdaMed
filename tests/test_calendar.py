from datetime import date

from app.calendar_ics import build_ics
from app.models import Medication
from tests.conftest import register


def med(**kw):
    base = dict(id=7, name="Losartán 50 mg", notes="con comida, en ayunas", times=["08:00", "20:00"],
                start_date=date(2026, 11, 27), end_date=None, patient_id=1)
    base.update(kw)
    return Medication(**base)


def test_ics_has_daily_event_with_alarm_per_time():
    ics = build_ics([med()], "https://app.example")
    assert ics.startswith("BEGIN:VCALENDAR\r\n") and ics.endswith("END:VCALENDAR\r\n")
    assert ics.count("BEGIN:VEVENT") == 2
    assert "DTSTART:20261127T080000" in ics and "DTSTART:20261127T200000" in ics
    assert ics.count("RRULE:FREQ=DAILY\r\n") == 2
    assert ics.count("BEGIN:VALARM") == 2 and "TRIGGER:PT0M" in ics
    assert "UID:recuerdamed-med7-0800@recuerdamed" in ics
    assert r"con comida\, en ayunas" in ics  # comas escapadas


def test_ics_until_for_limited_treatment():
    ics = build_ics([med(end_date=date(2026, 12, 3))], "https://app.example")
    assert "RRULE:FREQ=DAILY;UNTIL=20261203T235959" in ics


def test_ics_lines_folded():
    ics = build_ics([med(name="X" * 200)], "https://app.example")
    assert all(len(line.encode()) <= 75 for line in ics.split("\r\n"))


def test_calendar_endpoint_requires_signed_link(client):
    h, me = register(client, "Rosa")
    client.post("/api/medicamentos", headers=h, json={"name": "Metformina", "times": ["08:00"]})
    url = client.post("/api/calendario", headers=h).json()["url"]
    path = url.split("testserver", 1)[1]
    r = client.get(path)
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/calendar")
    assert "Metformina" in r.text
    assert client.get(f"/calendario.ics?p={me['id']}&t=falso").status_code == 403


def test_caregiver_cannot_get_strangers_calendar_link(client):
    h1, rosa = register(client, "Rosa")
    h2, _ = register(client, "Extraño")
    assert client.post(f"/api/calendario?patient_id={rosa['id']}", headers=h2).status_code == 403
