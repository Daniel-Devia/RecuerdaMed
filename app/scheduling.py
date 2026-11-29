"""Fechas, zonas horarias y generación de tomas."""
from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
from typing import List, Optional, Tuple
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Dose, Medication, Person, utcnow

def local_today(person: Person, now_utc: Optional[datetime] = None) -> date:
    now_utc = now_utc or utcnow()
    return now_utc.replace(tzinfo=timezone.utc).astimezone(ZoneInfo(person.timezone)).date()


def to_utc_naive(d: date, hhmm: str, tz: str) -> datetime:
    local = datetime.combine(d, time.fromisoformat(hhmm), tzinfo=ZoneInfo(tz))
    return local.astimezone(timezone.utc).replace(tzinfo=None)


def fmt_time(hhmm: str) -> str:
    h, m = map(int, hhmm.split(":"))
    suffix = "am" if h < 12 else "pm"
    return f"{(h % 12) or 12}:{m:02d} {suffix}"


def utc_to_local_str(dt: datetime, tz: str) -> str:
    return fmt_time(dt.replace(tzinfo=timezone.utc).astimezone(ZoneInfo(tz)).strftime("%H:%M"))


def day_bounds_utc(person: Person, day: date) -> Tuple[datetime, datetime]:
    start = to_utc_naive(day, "00:00", person.timezone)
    return start, start + timedelta(days=1)


def create_medication(db: Session, patient: Person, name: str, times: List[str], days: Optional[int],
                      notes: str = "", now_utc: Optional[datetime] = None) -> Medication:
    start = local_today(patient, now_utc)
    med = Medication(patient_id=patient.id, patient=patient, name=name, notes=notes, times=sorted(set(times)),
                     start_date=start,
                     end_date=start + timedelta(days=days - 1) if days else None)
    db.add(med)
    db.flush()
    generate_doses(db, med, now_utc=now_utc)
    return med


def generate_doses(db: Session, med: Medication, days_ahead: int = 2, now_utc: Optional[datetime] = None) -> int:
    """Crea las tomas futuras de los próximos días (idempotente)."""
    now_utc = now_utc or utcnow()
    tz = med.patient.timezone
    today = local_today(med.patient, now_utc)
    if med.end_date and today > med.end_date:
        med.active = False
        return 0
    existing = set(db.scalars(select(Dose.scheduled_at).where(Dose.medication_id == med.id)))
    created = 0
    for offset in range(days_ahead + 1):
        d = today + timedelta(days=offset)
        if d < med.start_date or (med.end_date and d > med.end_date):
            continue
        for hhmm in med.times:
            at = to_utc_naive(d, hhmm, tz)
            if at < now_utc or at in existing:
                continue
            db.add(Dose(medication_id=med.id, patient_id=med.patient_id, scheduled_at=at))
            existing.add(at)
            created += 1
    return created


def refill_all(db: Session, days_ahead: int = 2, now_utc: Optional[datetime] = None) -> int:
    meds = db.scalars(select(Medication).where(Medication.active.is_(True))).all()
    return sum(generate_doses(db, m, days_ahead, now_utc) for m in meds)
