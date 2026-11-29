"""Convierte la posología extraída en horarios y genera las tomas (Dose)."""
from __future__ import annotations

import re
from datetime import date, datetime, time, timedelta, timezone
from typing import List, Optional
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.extraction import ExtractedMedication, PrescriptionExtraction
from app.models import utcnow
from app.models import Dose, Medication, Person, Prescription

# Horarios por defecto cuando la receta dice "N veces al día" sin horas concretas.
TIMES_PER_DAY_DEFAULTS = {
    1: ["08:00"],
    2: ["08:00", "20:00"],
    3: ["07:00", "13:00", "19:00"],
    4: ["06:00", "12:00", "18:00", "22:00"],
}
FIRST_DOSE = time(8, 0)
_HHMM = re.compile(r"^([01]?\d|2[0-3]):([0-5]\d)$")


def derive_times(med: ExtractedMedication) -> List[str]:
    """Devuelve las horas locales (HH:MM) de cada día, o [] si no se puede programar."""
    if med.as_needed:
        return []
    explicit = sorted({f"{int(m.group(1)):02d}:{m.group(2)}" for t in med.specific_times if (m := _HHMM.match(t.strip()))})
    if explicit:
        return explicit
    if med.frequency_hours and 1 <= med.frequency_hours <= 24 and 24 % med.frequency_hours == 0:
        start = datetime.combine(date.today(), FIRST_DOSE)
        n = 24 // med.frequency_hours
        return sorted((start + timedelta(hours=med.frequency_hours * i)).strftime("%H:%M") for i in range(n))
    if med.times_per_day and med.times_per_day in TIMES_PER_DAY_DEFAULTS:
        return TIMES_PER_DAY_DEFAULTS[med.times_per_day]
    if med.times_per_day:  # 5+ veces al día: repartir en 24 h
        step = 24 / med.times_per_day
        start = datetime.combine(date.today(), FIRST_DOSE)
        return sorted((start + timedelta(hours=step * i)).strftime("%H:%M") for i in range(med.times_per_day))
    return []


def local_today(person: Person, now_utc: Optional[datetime] = None) -> date:
    now_utc = now_utc or utcnow()
    return now_utc.replace(tzinfo=timezone.utc).astimezone(ZoneInfo(person.timezone)).date()


def to_utc_naive(d: date, hhmm: str, tz: str) -> datetime:
    h, m = map(int, hhmm.split(":"))
    local = datetime.combine(d, time(h, m), tzinfo=ZoneInfo(tz))
    return local.astimezone(timezone.utc).replace(tzinfo=None)


def utc_to_local_str(dt: datetime, tz: str) -> str:
    return dt.replace(tzinfo=timezone.utc).astimezone(ZoneInfo(tz)).strftime("%I:%M %p").lstrip("0").lower()


def activate_prescription(db: Session, rx: Prescription, now_utc: Optional[datetime] = None) -> List[Medication]:
    """Crea los Medication programables de una receta confirmada y sus primeras tomas."""
    extraction = PrescriptionExtraction.model_validate(rx.extracted)
    patient = rx.patient
    start = local_today(patient, now_utc)
    meds: List[Medication] = []
    for item in extraction.medications:
        times = derive_times(item)
        if not times:
            continue
        end = start + timedelta(days=item.duration_days - 1) if item.duration_days else None
        med = Medication(
            prescription_id=rx.id,
            patient_id=patient.id,
            name=item.name,
            dose=item.dose,
            instructions=item.instructions,
            times=times,
            start_date=start,
            end_date=end,
        )
        db.add(med)
        meds.append(med)
    db.flush()
    for med in meds:
        generate_doses(db, med, now_utc=now_utc)
    return meds


def generate_doses(db: Session, med: Medication, days_ahead: int = 2, now_utc: Optional[datetime] = None) -> int:
    """Crea las tomas futuras de los próximos `days_ahead` días (idempotente)."""
    now_utc = now_utc or utcnow()
    tz = med.patient.timezone
    today = local_today(med.patient, now_utc)
    existing = set(db.scalars(select(Dose.scheduled_at).where(Dose.medication_id == med.id)))
    created = 0
    for offset in range(days_ahead + 1):
        d = today + timedelta(days=offset)
        if d < med.start_date or (med.end_date and d > med.end_date):
            continue
        for hhmm in med.times:
            at = to_utc_naive(d, hhmm, tz)
            if at < now_utc or at in existing:
                continue  # no programar tomas que ya pasaron (p. ej. la de las 8:00 si la receta llega a las 10:00)
            db.add(Dose(medication_id=med.id, patient_id=med.patient_id, scheduled_at=at))
            existing.add(at)
            created += 1
    if med.end_date and today > med.end_date:
        med.active = False
    return created


def refill_all(db: Session, days_ahead: int = 2, now_utc: Optional[datetime] = None) -> int:
    meds = db.scalars(select(Medication).where(Medication.active.is_(True))).all()
    return sum(generate_doses(db, m, days_ahead, now_utc) for m in meds)
