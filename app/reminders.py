"""Motor de recordatorios.

Ciclo de cada toma (las tomas de la misma persona a la misma hora van juntas, en un solo aviso):

  1. AVISO        a la hora: «Es hora de tomar …» (suena una vez)
  2. MARGEN       grace_minutes para tomarla; si confirma, termina
  3. RECONFIRMAR  alarma que no para (app abierta) / notificación cada confirm_repeat_minutes
                  hasta que valide qué medicamento tomó
  4. CUIDADOR     tras max_confirmations sin respuesta → alerta al cuidador y la toma queda «no confirmada»
"""
from __future__ import annotations

import logging
from collections import defaultdict
from datetime import datetime, timedelta
from typing import Dict, List, Optional, Tuple

from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session

from app import push
from app.accounts import caregivers_of
from app.config import get_settings
from app.models import AppState, Dose, DoseStatus, Person, utcnow
from app.scheduling import refill_all, utc_to_local_str

log = logging.getLogger(__name__)

Slot = Tuple[int, datetime]  # (paciente, hora programada)


def notify(db: Session, person: Person, payload: dict) -> int:
    """Envía a todos los dispositivos de la persona. Devuelve cuántos lo recibieron."""
    delivered = 0
    for sub in list(person.subscriptions):
        try:
            ok = push.sender().send(sub.info(), payload)
        except Exception:
            log.exception("Error enviando push a la suscripción %s", sub.id)
            continue
        if ok:
            delivered += 1
        else:
            db.delete(sub)  # el navegador anuló el permiso o desinstalaron la app
    return delivered


def slot_tag(dose: Dose) -> str:
    """Identificador de la notificación: las de la misma hora se reemplazan entre sí."""
    return f"slot-{dose.patient_id}-{dose.scheduled_at:%Y%m%d%H%M}"


def _lines(doses: List[Dose]) -> str:
    return "\n".join(f"• {d.medication.name}" + (f" ({d.medication.notes})" if d.medication.notes else "") for d in doses)


def _actions(doses: List[Dose], taken_label: str) -> list:
    # Con un solo medicamento se puede confirmar desde la notificación (el botón dice cuál es).
    # Con varios, se abre la app para marcar uno por uno.
    if len(doses) != 1:
        return []
    return [{"action": "taken", "title": f"{taken_label} {doses[0].medication.name}"[:40]},
            {"action": "snooze", "title": "⏰ 10 min"}]


def slot_payload(doses: List[Dose], phase: str) -> dict:
    first = doses[0]
    hora = utc_to_local_str(first.scheduled_at, first.patient.timezone)
    if phase == "notice":
        title = "💊 Es hora de tu medicamento" if len(doses) == 1 else f"💊 Es hora de tus {len(doses)} medicamentos"
        body = f"{hora}\n{_lines(doses)}\nTómalo y luego confirma."
    else:
        title = "🔔 Confirma: ¿ya tomaste tu medicamento?"
        body = f"Era a las {hora}\n{_lines(doses)}"
    return {
        "title": title, "body": body, "tag": slot_tag(first), "phase": phase,
        "url": "/?dosis=" + ",".join(str(d.id) for d in doses),
        "dose_id": first.id if len(doses) == 1 else None,
        "token": push.action_token(first.id) if len(doses) == 1 else None,
        "actions": _actions(doses, "✅ Tomé"),
    }


def caregiver_payload(doses: List[Dose], now: Optional[datetime] = None) -> dict:
    p, first = doses[0].patient, doses[0]
    hora = utc_to_local_str(first.scheduled_at, p.timezone)
    names = ", ".join(d.medication.name for d in doses)
    minutes = max(0, round(((now or utcnow()) - first.scheduled_at).total_seconds() / 60))
    avisos = 1 + max(d.reminders_sent for d in doses)  # aviso inicial + reconfirmaciones
    return {
        "title": f"⚠️ {p.name} no ha confirmado su medicamento",
        "body": (f"💊 {names}\n🕒 Programado a las {hora} · sin confirmar hace {minutes} min\n"
                 f"🔔 Le enviamos {avisos} avisos. Te sugerimos llamar a {p.name}."),
        "tag": f"cg-{slot_tag(first)}", "url": "/#cuidar",
        "dose_id": first.id if len(doses) == 1 else None,
        "token": push.action_token(first.id) if len(doses) == 1 else None,
        "actions": [{"action": "taken", "title": "✅ Ya la tomó"}] if len(doses) == 1 else [],
    }


def _group(doses: List[Dose]) -> Dict[Slot, List[Dose]]:
    groups: Dict[Slot, List[Dose]] = defaultdict(list)
    for d in doses:
        groups[(d.patient_id, d.scheduled_at)].append(d)
    return groups


def tick(db: Session, now: Optional[datetime] = None) -> dict:
    """Se ejecuta cada minuto."""
    now = now or utcnow()
    s = get_settings()
    stats = {"notices": 0, "confirmations": 0, "caregiver": 0, "missed": 0}

    # 1. AVISO: llegó la hora (o terminó el «recuérdame en 10 min»)
    due = db.scalars(select(Dose).where(Dose.status == DoseStatus.pending, or_(
        and_(Dose.snooze_until.is_(None), Dose.scheduled_at <= now), Dose.snooze_until <= now,
    ))).all()
    fresh = []
    for dose in due:
        if dose.patient.paused or dose.patient.needs_accept:
            continue  # en pausa, o el perfil aún no se ha aceptado en su teléfono
        if dose.snooze_until is None and dose.scheduled_at < now - timedelta(minutes=s.stale_after_minutes):
            dose.status = DoseStatus.missed  # p. ej. el servidor estuvo caído: no avisar horas tarde
            stats["missed"] += 1
            continue
        fresh.append(dose)
    for doses in _group(fresh).values():
        notify(db, doses[0].patient, slot_payload(doses, "notice"))
        for d in doses:
            d.status, d.reminders_sent, d.last_reminded_at, d.snooze_until = DoseStatus.notified, 0, now, None
        stats["notices"] += 1

    # 2→3. Terminó el margen sin confirmar → RECONFIRMACIÓN
    grace_over = db.scalars(select(Dose).where(
        Dose.status == DoseStatus.notified,
        Dose.last_reminded_at <= now - timedelta(minutes=s.grace_minutes))).all()
    # 3. La reconfirmación se repite cada pocos minutos
    repeat_due = db.scalars(select(Dose).where(
        Dose.status == DoseStatus.confirming,
        Dose.last_reminded_at <= now - timedelta(minutes=s.confirm_repeat_minutes))).all()

    for doses in _group(list(grace_over) + list(repeat_due)).values():
        if any(d.patient.paused or d.patient.needs_accept for d in doses):
            continue
        sent = max(d.reminders_sent for d in doses if d.status == DoseStatus.confirming) \
            if any(d.status == DoseStatus.confirming for d in doses) else 0
        if sent < s.max_confirmations:
            notify(db, doses[0].patient, slot_payload(doses, "confirm"))
            for d in doses:
                d.status, d.reminders_sent, d.last_reminded_at = DoseStatus.confirming, sent + 1, now
            stats["confirmations"] += 1
            continue
        # 4. FAMILIA: se avisa a todos los que acompañan al paciente
        family = [c for c in caregivers_of(db, doses[0].patient) if not c.paused]
        for cg in family:
            notify(db, cg, caregiver_payload(doses, now))
        if family:
            for d in doses:
                d.caregiver_alerted_at = now
            stats["caregiver"] += len(family)
        for d in doses:
            d.status = DoseStatus.missed
        stats["missed"] += len(doses)

    heartbeat(db, now)
    db.commit()
    return stats


def heartbeat(db: Session, now: datetime) -> None:
    """Deja constancia de que el ciclo de recordatorios corrió (el panel avisa si se detiene)."""
    row = db.get(AppState, "last_tick")
    if row is None:
        db.add(AppState(key="last_tick", value="", updated_at=now))
    else:
        row.updated_at = now


def last_tick(db: Session) -> Optional[datetime]:
    row = db.get(AppState, "last_tick")
    return row.updated_at if row else None


def daily_refill(db: Session, now: Optional[datetime] = None) -> int:
    created = refill_all(db, get_settings().schedule_days_ahead, now)
    db.commit()
    return created
