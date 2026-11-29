"""Panel de administración: alta de usuarios, enlaces de acceso, medicamentos e historial."""
from __future__ import annotations

import hmac
import logging
import os
import secrets
from datetime import timedelta
from functools import lru_cache
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import reminders
from app.accounts import access_url, delete_person, new_token
from app.calendar_ics import calendar_status
from app.config import get_settings
from app.main import MedIn, _valid_tz, get_db
from app.models import Dose, DoseStatus, Medication, Person, utcnow
from app.scheduling import create_medication, fmt_time, utc_to_local_str

log = logging.getLogger(__name__)


@lru_cache
def admin_key() -> str:
    configured = get_settings().admin_key.strip()
    if configured:
        return configured
    if os.environ.get("VERCEL"):
        raise RuntimeError("Falta la variable ADMIN_KEY en Vercel")
    path = Path(get_settings().data_dir) / "admin.key"
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(secrets.token_urlsafe(24))
        path.chmod(0o600)
        log.warning("Clave del panel /admin creada en %s", path.resolve())
    return path.read_text().strip()


def require_admin(x_admin_key: str = Header(default="")) -> None:
    if not x_admin_key or not hmac.compare_digest(x_admin_key, admin_key()):
        raise HTTPException(401, "Clave de administrador incorrecta")


router = APIRouter(prefix="/api/admin", dependencies=[Depends(require_admin)])


class UserIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    timezone: Optional[str] = None
    consent: bool = True
    caregiver_id: Optional[int] = None


class UserPatch(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=120)
    paused: Optional[bool] = None
    caregiver_id: Optional[int] = None
    remove_caregiver: bool = False


def _get_user(db: Session, user_id: int) -> Person:
    p = db.get(Person, user_id)
    if not p:
        raise HTTPException(404, "Usuario no encontrado")
    return p


def _adherence(db: Session, person_id: int, days: int = 7) -> dict:
    since = utcnow() - timedelta(days=days)
    rows = dict(db.execute(
        select(Dose.status, func.count()).where(Dose.patient_id == person_id, Dose.scheduled_at >= since,
                                                Dose.status.in_([DoseStatus.taken, DoseStatus.missed]))
        .group_by(Dose.status)).all())
    taken, missed = rows.get(DoseStatus.taken, 0), rows.get(DoseStatus.missed, 0)
    total = taken + missed
    return {"taken": taken, "missed": missed, "pct": round(100 * taken / total) if total else None}


def _summary(db: Session, p: Person) -> dict:
    active = list(db.scalars(select(Medication).where(Medication.patient_id == p.id, Medication.active.is_(True))))
    meds = len(active)
    patients = db.scalars(select(Person.name).where(Person.caregiver_id == p.id)).all()
    return {
        "id": p.id, "name": p.name, "timezone": p.timezone, "paused": p.paused,
        "created_at": p.created_at.isoformat() + "Z", "consent_at": p.consent_at.isoformat() + "Z",
        "devices": len(p.subscriptions), "active_meds": meds,
        "caregiver": {"id": p.caregiver.id, "name": p.caregiver.name} if p.caregiver else None,
        "patients": list(patients), "adherence_7d": _adherence(db, p.id),
        "calendar": calendar_status(p.calendar_signature, active),
    }


@router.get("/estado")
def system_state(db: Session = Depends(get_db)):
    last = reminders.last_tick(db)
    minutes = round((utcnow() - last).total_seconds() / 60, 1) if last else None
    return {"last_tick": last.isoformat() + "Z" if last else None, "minutes_since_last_tick": minutes,
            "ok": minutes is not None and minutes <= 3}


@router.get("/usuarios")
def list_users(db: Session = Depends(get_db)):
    people = db.scalars(select(Person).order_by(Person.name)).all()
    return [_summary(db, p) for p in people]


@router.post("/usuarios")
def create_user(data: UserIn, request: Request, db: Session = Depends(get_db)):
    if not data.consent:
        raise HTTPException(400, "Confirma que la persona autorizó el tratamiento de sus datos")
    token, token_hash = new_token()
    p = Person(token_hash=token_hash, name=data.name.strip(), timezone=_valid_tz(data.timezone), consent_at=utcnow())
    if data.caregiver_id:
        p.caregiver_id = _get_user(db, data.caregiver_id).id
    db.add(p)
    db.commit()
    return {"user": _summary(db, p), "access_url": access_url(str(request.base_url), token)}


@router.get("/usuarios/{user_id}")
def user_detail(user_id: int, db: Session = Depends(get_db)):
    p = _get_user(db, user_id)
    meds = db.scalars(select(Medication).where(Medication.patient_id == p.id, Medication.active.is_(True))
                      .order_by(Medication.id)).all()
    now = utcnow()
    doses = db.scalars(select(Dose).where(Dose.patient_id == p.id, Dose.scheduled_at >= now - timedelta(days=7),
                                          Dose.scheduled_at <= now + timedelta(days=1))
                       .order_by(Dose.scheduled_at.desc())).all()
    return {
        **_summary(db, p),
        "meds": [{"id": m.id, "name": m.name, "notes": m.notes, "times_label": [fmt_time(t) for t in m.times],
                  "end_date": m.end_date.isoformat() if m.end_date else None} for m in meds],
        "doses": [{"id": d.id, "day": d.scheduled_at.isoformat() + "Z", "time": utc_to_local_str(d.scheduled_at, p.timezone),
                   "name": d.medication.name, "status": d.status.value} for d in doses],
    }


@router.patch("/usuarios/{user_id}")
def update_user(user_id: int, data: UserPatch, db: Session = Depends(get_db)):
    p = _get_user(db, user_id)
    if data.name is not None:
        p.name = data.name.strip()
    if data.paused is not None:
        p.paused = data.paused
    if data.remove_caregiver:
        p.caregiver_id = None
    elif data.caregiver_id is not None:
        if data.caregiver_id == p.id:
            raise HTTPException(400, "Una persona no puede ser su propio cuidador")
        p.caregiver_id = _get_user(db, data.caregiver_id).id
    db.commit()
    return _summary(db, p)


@router.post("/usuarios/{user_id}/acceso")
def new_access(user_id: int, request: Request, db: Session = Depends(get_db)):
    """Nuevo enlace de acceso. El anterior deja de funcionar (útil si perdió el teléfono)."""
    p = _get_user(db, user_id)
    token, p.token_hash = new_token()
    db.commit()
    return {"access_url": access_url(str(request.base_url), token)}


@router.post("/usuarios/{user_id}/medicamentos")
def add_med(user_id: int, data: MedIn, db: Session = Depends(get_db)):
    p = _get_user(db, user_id)
    med = create_medication(db, p, data.name.strip(), data.times, data.days, notes=data.notes.strip())
    db.commit()
    return {"id": med.id}


@router.delete("/medicamentos/{med_id}")
def remove_med(med_id: int, db: Session = Depends(get_db)):
    med = db.get(Medication, med_id)
    if not med:
        raise HTTPException(404)
    med.active = False
    for d in db.scalars(select(Dose).where(Dose.medication_id == med.id, Dose.status == DoseStatus.pending)):
        db.delete(d)
    db.commit()
    return {"ok": True}


@router.delete("/usuarios/{user_id}")
def remove_user(user_id: int, db: Session = Depends(get_db)):
    delete_person(db, _get_user(db, user_id))
    db.commit()
    return {"ok": True}
