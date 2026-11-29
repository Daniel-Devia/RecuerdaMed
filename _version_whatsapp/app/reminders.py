"""Motor de recordatorios: WhatsApp → llamada → cuidador."""
from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Optional

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app import services
from app.config import get_settings
from app.models import utcnow
from app.models import Dose, DoseStatus, Person
from app.scheduling import refill_all, utc_to_local_str

log = logging.getLogger(__name__)

WINDOW_24H = timedelta(hours=23, minutes=50)


def _med_text(dose: Dose) -> str:
    m = dose.medication
    text = f"{m.name} ({m.dose})"
    return f"{text}. {m.instructions}" if m.instructions else text


def send_whatsapp_reminder(person: Person, dose: Dose, now: datetime) -> None:
    wa, s = services.messenger(), get_settings()
    buttons = [(f"taken:{dose.id}", "✅ Ya la tomé"), (f"snooze:{dose.id}", f"⏰ En {s.snooze_minutes} min")]
    if person.last_inbound_at and now - person.last_inbound_at < WINDOW_24H:
        # Dentro de la ventana de 24 h se puede enviar un mensaje interactivo normal.
        wa.send_buttons(person.phone, f"💊 Hola {person.name or ''}, es hora de tomar *{_med_text(dose)}*.".replace("  ", " "), buttons)
    else:
        # Fuera de la ventana, Meta exige una plantilla aprobada.
        wa.send_template(person.phone, s.reminder_template,
                         [person.name or "👋", _med_text(dose)], [b[0] for b in buttons])


def alert_caregiver(dose: Dose, now: datetime) -> bool:
    patient, s = dose.patient, get_settings()
    cg = patient.caregiver
    if not cg or cg.consent_at is None or cg.opted_out:
        return False
    when = utc_to_local_str(dose.scheduled_at, patient.timezone)
    wa = services.messenger()
    if cg.last_inbound_at and now - cg.last_inbound_at < WINDOW_24H:
        wa.send_buttons(cg.phone, f"⚠️ {patient.display_name} no ha confirmado la toma de *{_med_text(dose)}* "
                                  f"de las {when}, ni por WhatsApp ni por llamada.",
                        [(f"taken:{dose.id}", "Ya la tomó")])
    else:
        wa.send_template(cg.phone, s.caregiver_template, [patient.display_name, dose.medication.name, when],
                         [f"taken:{dose.id}"])
    return True


def tick(db: Session, now: Optional[datetime] = None) -> dict:
    """Se ejecuta cada minuto. Devuelve contadores (útil para logs y tests)."""
    now = now or utcnow()
    s = get_settings()
    stats = {"whatsapp": 0, "calls": 0, "caregiver": 0, "missed": 0}

    # 1. Tomas que vencen ahora (o snooze cumplido) → WhatsApp
    due = db.scalars(select(Dose).where(
        Dose.status == DoseStatus.pending,
        or_(Dose.snooze_until.is_(None) & (Dose.scheduled_at <= now), Dose.snooze_until <= now),
    )).all()
    for dose in due:
        if dose.patient.opted_out:
            continue
        if dose.snooze_until is None and dose.scheduled_at < now - timedelta(minutes=s.stale_after_minutes):
            dose.status = DoseStatus.missed  # p. ej. el servidor estuvo caído: no avisar horas tarde
            stats["missed"] += 1
            continue
        try:
            send_whatsapp_reminder(dose.patient, dose, now)
        except Exception:
            log.exception("Fallo enviando WhatsApp de la toma %s", dose.id)
            continue
        dose.status, dose.notified_at, dose.snooze_until = DoseStatus.notified, now, None
        stats["whatsapp"] += 1
    db.commit()

    # 2. Sin confirmar por WhatsApp → llamada
    to_call = db.scalars(select(Dose).where(
        Dose.status == DoseStatus.notified,
        Dose.notified_at <= now - timedelta(minutes=s.call_after_minutes),
    )).all()
    for dose in to_call:
        try:
            services.caller().call_for_dose(dose.patient.phone, dose.id)
        except Exception:
            log.exception("Fallo llamando por la toma %s", dose.id)
        # Aunque la llamada falle, avanzamos para que el cuidador reciba la alerta.
        dose.status, dose.called_at = DoseStatus.called, now
        stats["calls"] += 1
    db.commit()

    # 3. Sin confirmar tras la llamada → cuidador y se marca como no tomada
    to_escalate = db.scalars(select(Dose).where(
        Dose.status == DoseStatus.called,
        Dose.called_at <= now - timedelta(minutes=s.caregiver_after_minutes),
    )).all()
    for dose in to_escalate:
        try:
            if alert_caregiver(dose, now):
                dose.caregiver_alerted_at = now
                stats["caregiver"] += 1
        except Exception:
            log.exception("Fallo avisando al cuidador por la toma %s", dose.id)
        dose.status = DoseStatus.missed
        stats["missed"] += 1
    db.commit()
    return stats


def daily_refill(db: Session, now: Optional[datetime] = None) -> int:
    created = refill_all(db, get_settings().schedule_days_ahead, now)
    db.commit()
    return created
