"""RecuerdaDoc web: API + app instalable (PWA) con notificaciones push."""
from __future__ import annotations

import hmac
import logging
import re
import secrets
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import List, Optional
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from dotenv import load_dotenv

load_dotenv()

from apscheduler.schedulers.background import BackgroundScheduler  # noqa: E402
from fastapi import Depends, FastAPI, Header, HTTPException, Request  # noqa: E402
from fastapi.responses import FileResponse, Response  # noqa: E402
from fastapi.staticfiles import StaticFiles  # noqa: E402
from pydantic import BaseModel, Field, field_validator  # noqa: E402
from sqlalchemy import select  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from app import push, reminders  # noqa: E402
from app.accounts import (access_url, caregivers_of, delete_person, hash_token, is_caregiver, link, new_token,  # noqa: E402
                          patients_of, unlink)
from app.calendar_ics import build_ics, calendar_status, meds_signature  # noqa: E402
from app.config import get_settings  # noqa: E402
from app.db import SessionLocal, init_db, is_serverless  # noqa: E402
from app.models import Dose, DoseStatus, Invite, Medication, Person, PushSubscription, utcnow  # noqa: E402
from app.scheduling import create_medication, day_bounds_utc, fmt_time, local_today, utc_to_local_str  # noqa: E402

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("recuerdamed")
STATIC = Path(__file__).parent / "static"
HHMM = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


def _run_tick():
    with SessionLocal() as db:
        stats = reminders.tick(db)
        if any(stats.values()):
            log.info("recordatorios %s", stats)


def _run_refill():
    with SessionLocal() as db:
        reminders.daily_refill(db)


_db_ready = False


def ensure_db() -> None:
    """Crea/actualiza las tablas una vez por proceso (en Vercel no siempre se ejecuta el lifespan)."""
    global _db_ready
    if not _db_ready:
        init_db()
        _db_ready = True


@asynccontextmanager
async def lifespan(app: FastAPI):
    ensure_db()
    push.vapid_keys()
    scheduler = None
    if get_settings().run_scheduler and not is_serverless():
        from app.admin import admin_key
        admin_key()
        scheduler = BackgroundScheduler(timezone="UTC")
        scheduler.add_job(_run_tick, "interval", seconds=30, id="tick", max_instances=1, coalesce=True)
        scheduler.add_job(_run_refill, "interval", hours=6, id="refill", next_run_time=datetime.now(timezone.utc))
        scheduler.start()
    yield
    if scheduler:
        scheduler.shutdown(wait=False)


app = FastAPI(title="RecuerdaDoc", lifespan=lifespan)


# ---------------------------------------------------------------- dependencias

def get_db():
    ensure_db()
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


_hash = hash_token


def current_person(authorization: str = Header(default=""), db: Session = Depends(get_db)) -> Person:
    token = authorization.removeprefix("Bearer ").strip()
    person = db.scalar(select(Person).where(Person.token_hash == _hash(token))) if token else None
    if not person:
        raise HTTPException(401, "Sesión no válida")
    return person


def _target(db: Session, me: Person, patient_id: Optional[int]) -> Person:
    """La persona sobre la que se actúa: yo, o un paciente al que cuido."""
    if not patient_id or patient_id == me.id:
        return me
    patient = db.get(Person, patient_id)
    if not patient or not is_caregiver(db, me, patient):
        raise HTTPException(403, "No eres cuidador de esta persona")
    return patient


def _valid_tz(tz: Optional[str]) -> str:
    try:
        ZoneInfo(tz or "")
        return tz  # type: ignore[return-value]
    except (ZoneInfoNotFoundError, ValueError):
        return get_settings().default_timezone


# ---------------------------------------------------------------- esquemas

class RegistroIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    timezone: Optional[str] = None
    consent: bool = True  # se acepta al pulsar «Empezar» (aviso bajo el botón)
    invite: Optional[str] = None


class YoPatch(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=120)
    timezone: Optional[str] = None
    paused: Optional[bool] = None


class MedIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    notes: str = Field(default="", max_length=300)
    times: List[str] = Field(min_length=1, max_length=12)
    days: Optional[int] = Field(default=None, ge=1, le=3650)
    patient_id: Optional[int] = None

    @field_validator("times")
    @classmethod
    def _times(cls, v: List[str]) -> List[str]:
        bad = [t for t in v if not HHMM.match(t)]
        if bad:
            raise ValueError(f"Hora no válida: {bad[0]}")
        return sorted(set(v))


class SubIn(BaseModel):
    endpoint: str = Field(max_length=2000)
    keys: dict


class CodeIn(BaseModel):
    code: str = Field(max_length=32)


# ---------------------------------------------------------------- cuenta

def _today_summary(db: Session, p: Person) -> dict:
    start, end = day_bounds_utc(p, local_today(p))
    doses = db.scalars(select(Dose).where(Dose.patient_id == p.id, Dose.scheduled_at >= start, Dose.scheduled_at < end)).all()
    now = utcnow()
    return {
        "total": len(doses),
        "taken": sum(d.status == DoseStatus.taken for d in doses),
        "missed": sum(d.status == DoseStatus.missed for d in doses),
        "waiting": sum(d.status in (DoseStatus.notified, DoseStatus.confirming) for d in doses),
        "upcoming": sum(d.status == DoseStatus.pending and d.scheduled_at > now for d in doses),
    }


def _me_out(db: Session, me: Person) -> dict:
    return {
        "id": me.id, "name": me.name, "timezone": me.timezone, "paused": me.paused,
        "needs_accept": bool(me.needs_accept),
        "prepared_by": me.prepared_by.name if me.prepared_by else None,
        "caregivers": [{"id": c.id, "name": c.name} for c in caregivers_of(db, me)],
        "patients": [{"id": p.id, "name": p.name, "needs_accept": bool(p.needs_accept), "devices": len(p.subscriptions),
                      "today": _today_summary(db, p)} for p in patients_of(db, me)],
        "devices": len(me.subscriptions),
        "vapid_public_key": push.vapid_keys()[1],
    }


@app.post("/api/registro")
def registro(data: RegistroIn, db: Session = Depends(get_db)):
    if not data.consent:
        raise HTTPException(400, "Se necesita tu autorización para guardar tus datos de salud")
    token = secrets.token_urlsafe(32)
    me = Person(token_hash=_hash(token), name=data.name.strip(), timezone=_valid_tz(data.timezone), consent_at=utcnow(),
                needs_accept=False)
    db.add(me)
    db.flush()
    if data.invite:
        _accept_invite(db, me, data.invite)
    db.commit()
    return {"token": token, "me": _me_out(db, me)}


@app.get("/api/yo")
def yo(me: Person = Depends(current_person), db: Session = Depends(get_db)):
    return _me_out(db, me)


@app.patch("/api/yo")
def yo_patch(data: YoPatch, me: Person = Depends(current_person), db: Session = Depends(get_db)):
    if data.name is not None:
        me.name = data.name.strip()
    if data.timezone is not None:
        me.timezone = _valid_tz(data.timezone)
    if data.paused is not None:
        me.paused = data.paused
    db.commit()
    return _me_out(db, me)


@app.delete("/api/yo")
def yo_delete(me: Person = Depends(current_person), db: Session = Depends(get_db)):
    """Borra todos los datos de la persona (derecho de supresión)."""
    delete_person(db, me)
    db.commit()
    return {"ok": True}


# ---------------------------------------------------------------- medicamentos y tomas

def _dose_out(d: Dose, tz: str) -> dict:
    return {"id": d.id, "time": utc_to_local_str(d.scheduled_at, tz), "at": d.scheduled_at.isoformat() + "Z",
            "name": d.medication.name, "notes": d.medication.notes, "status": d.status.value,
            "reminders": d.reminders_sent, "slot": reminders.slot_tag(d)}


@app.get("/api/hoy")
def hoy(patient_id: Optional[int] = None, me: Person = Depends(current_person), db: Session = Depends(get_db)):
    who = _target(db, me, patient_id)
    start, end = day_bounds_utc(who, local_today(who))
    doses = db.scalars(select(Dose).where(Dose.patient_id == who.id, Dose.scheduled_at >= start,
                                          Dose.scheduled_at < end).order_by(Dose.scheduled_at)).all()
    return {"patient": {"id": who.id, "name": who.name}, "doses": [_dose_out(d, who.timezone) for d in doses]}


@app.get("/api/medicamentos")
def meds(patient_id: Optional[int] = None, me: Person = Depends(current_person), db: Session = Depends(get_db)):
    who = _target(db, me, patient_id)
    rows = db.scalars(select(Medication).where(Medication.patient_id == who.id, Medication.active.is_(True))
                      .order_by(Medication.id)).all()
    return [{"id": m.id, "name": m.name, "notes": m.notes, "times": m.times, "times_label": [fmt_time(t) for t in m.times],
             "end_date": m.end_date.isoformat() if m.end_date else None} for m in rows]


@app.post("/api/medicamentos")
def med_add(data: MedIn, me: Person = Depends(current_person), db: Session = Depends(get_db)):
    who = _target(db, me, data.patient_id)
    med = create_medication(db, who, data.name.strip(), data.times, data.days, notes=data.notes.strip())
    db.commit()
    nxt = db.scalar(select(Dose).where(Dose.medication_id == med.id).order_by(Dose.scheduled_at))
    return {"id": med.id, "next": utc_to_local_str(nxt.scheduled_at, who.timezone) if nxt else None}


@app.delete("/api/medicamentos/{med_id}")
def med_delete(med_id: int, me: Person = Depends(current_person), db: Session = Depends(get_db)):
    med = db.get(Medication, med_id)
    if not med:
        raise HTTPException(404)
    _target(db, me, med.patient_id)
    med.active = False
    for d in db.scalars(select(Dose).where(Dose.medication_id == med.id, Dose.status == DoseStatus.pending)):
        db.delete(d)
    db.commit()
    return {"ok": True}


def _dose_for_action(db: Session, dose_id: int, request: Request, t: str) -> Dose:
    dose = db.get(Dose, dose_id)
    if not dose:
        raise HTTPException(404)
    if t and push.check_action_token(dose_id, t):
        return dose  # desde la notificación
    me = current_person(request.headers.get("authorization", ""), db)
    _target(db, me, dose.patient_id)
    return dose


@app.post("/api/dosis/{dose_id}/tomada")
def dose_taken(dose_id: int, request: Request, t: str = "", db: Session = Depends(get_db)):
    dose = _dose_for_action(db, dose_id, request, t)
    if dose.status != DoseStatus.taken:
        dose.status, dose.taken_at, dose.snooze_until = DoseStatus.taken, utcnow(), None
        db.commit()
    return {"ok": True, "status": dose.status.value}


@app.post("/api/dosis/{dose_id}/posponer")
def dose_snooze(dose_id: int, request: Request, t: str = "", db: Session = Depends(get_db)):
    dose = _dose_for_action(db, dose_id, request, t)
    if dose.status != DoseStatus.taken:
        minutes = get_settings().snooze_minutes
        dose.status, dose.reminders_sent = DoseStatus.pending, 0
        dose.snooze_until = utcnow() + timedelta(minutes=minutes)
        db.commit()
    return {"ok": True, "status": dose.status.value}


class DosesIn(BaseModel):
    ids: List[int] = Field(min_length=1, max_length=20)


def _my_doses(db: Session, me: Person, ids: List[int]) -> List[Dose]:
    doses = [db.get(Dose, i) for i in ids]
    if any(d is None for d in doses):
        raise HTTPException(404, "Toma no encontrada")
    for d in doses:
        _target(db, me, d.patient_id)
    return doses


@app.post("/api/dosis/confirmar")
def doses_confirm(data: DosesIn, me: Person = Depends(current_person), db: Session = Depends(get_db)):
    """Validación: la persona marca exactamente qué medicamentos tomó."""
    now = utcnow()
    for d in _my_doses(db, me, data.ids):
        if d.status != DoseStatus.taken:
            d.status, d.taken_at, d.snooze_until = DoseStatus.taken, now, None
    db.commit()
    return {"ok": True}


@app.post("/api/dosis/posponer")
def doses_snooze(data: DosesIn, me: Person = Depends(current_person), db: Session = Depends(get_db)):
    minutes = get_settings().snooze_minutes
    for d in _my_doses(db, me, data.ids):
        if d.status != DoseStatus.taken:
            d.status, d.reminders_sent, d.snooze_until = DoseStatus.pending, 0, utcnow() + timedelta(minutes=minutes)
    db.commit()
    return {"ok": True, "minutes": minutes}


# ---------------------------------------------------------------- push

@app.post("/api/push/suscribir")
def subscribe(data: SubIn, me: Person = Depends(current_person), db: Session = Depends(get_db)):
    sub = db.scalar(select(PushSubscription).where(PushSubscription.endpoint == data.endpoint))
    if sub:
        sub.person_id, sub.keys = me.id, data.keys
    else:
        db.add(PushSubscription(person_id=me.id, endpoint=data.endpoint, keys=data.keys))
    db.commit()
    return {"ok": True}


@app.post("/api/push/prueba")
def push_test(me: Person = Depends(current_person), db: Session = Depends(get_db)):
    n = reminders.notify(db, me, {"title": "✅ ¡Las notificaciones funcionan!",
                                  "body": "Así te avisaremos cuando toque tu medicamento.", "tag": "prueba", "url": "/"})
    db.commit()
    return {"delivered": n}


# ---------------------------------------------------------------- calendario del teléfono

@app.post("/api/calendario")
def calendar_link(request: Request, patient_id: Optional[int] = None, me: Person = Depends(current_person),
                  db: Session = Depends(get_db)):
    who = _target(db, me, patient_id)
    base = str(request.base_url).rstrip("/")
    return {"url": f"{base}/calendario.ics?p={who.id}&t={push.calendar_token(who.id)}"}


def _active_meds(db: Session, person_id: int) -> list:
    return list(db.scalars(select(Medication).where(Medication.patient_id == person_id, Medication.active.is_(True))
                           .order_by(Medication.id)))


@app.get("/api/calendario/estado")
def calendar_state(patient_id: Optional[int] = None, me: Person = Depends(current_person), db: Session = Depends(get_db)):
    who = _target(db, me, patient_id)
    return {"status": calendar_status(who.calendar_signature, _active_meds(db, who.id)),
            "synced_at": who.calendar_synced_at.isoformat() + "Z" if who.calendar_synced_at else None}


@app.get("/calendario.ics", include_in_schema=False)
def calendar_file(request: Request, p: int, t: str = "", db: Session = Depends(get_db)):
    if not hmac.compare_digest(push.calendar_token(p), t):
        raise HTTPException(403)
    person = db.get(Person, p)
    if not person:
        raise HTTPException(404)
    meds = _active_meds(db, p)
    # "Seguro": registramos qué versión de los medicamentos quedó en el calendario del teléfono
    person.calendar_signature, person.calendar_synced_at = meds_signature(meds), utcnow()
    db.commit()
    ics = build_ics(meds, str(request.base_url).rstrip("/"))
    return Response(content=ics, media_type="text/calendar; charset=utf-8",
                    headers={"Content-Disposition": 'attachment; filename="recuerdadoc.ics"',
                             "Cache-Control": "no-store"})


# ---------------------------------------------------------------- reloj externo y salud

@app.api_route("/api/cron/tick", methods=["GET", "POST"], include_in_schema=False)
def cron_tick(x_cron_secret: str = Header(default=""), authorization: str = Header(default=""),
              db: Session = Depends(get_db)):
    """Lo llama Supabase (pg_cron) cada minuto cuando la app corre en Vercel."""
    expected = get_settings().cron_secret
    given = x_cron_secret or authorization.removeprefix("Bearer ").strip()
    if not expected or not hmac.compare_digest(given, expected):
        raise HTTPException(401)
    now = utcnow()
    if now.minute % 30 == 0 or reminders.last_tick(db) is None:
        reminders.daily_refill(db, now)  # genera las tomas de los próximos días
    return reminders.tick(db, now)


@app.get("/api/salud")
def health(db: Session = Depends(get_db)):
    """Para monitores externos: ok=false si los recordatorios llevan más de 3 minutos sin revisarse."""
    last = reminders.last_tick(db)
    minutes = round((utcnow() - last).total_seconds() / 60, 1) if last else None
    return {"ok": minutes is not None and minutes <= 3, "minutes_since_last_tick": minutes}


# ---------------------------------------------------------------- familia: acompañar y ser acompañado

INVITE_DAYS = 7


def _accept_invite(db: Session, caregiver: Person, code: str) -> Person:
    inv = db.get(Invite, code.strip())
    if not inv or inv.expires_at < utcnow():
        raise HTTPException(404, "La invitación no es válida o ya caducó. Pide un enlace nuevo.")
    if inv.patient_id == caregiver.id:
        raise HTTPException(400, "Este enlace es para que otras personas te acompañen.")
    link(db, inv.patient, caregiver)
    inv.uses += 1
    return inv.patient


@app.post("/api/invitacion")
def invite(request: Request, patient_id: Optional[int] = None, me: Person = Depends(current_person),
           db: Session = Depends(get_db)):
    """Enlace para que familiares acompañen a `patient_id` (o a mí). Sirve para varios familiares
    durante 7 días: se puede enviar al grupo de WhatsApp de la familia."""
    who = _target(db, me, patient_id)
    inv = Invite(code=secrets.token_urlsafe(9), patient_id=who.id, created_by_id=me.id,
                 expires_at=utcnow() + timedelta(days=INVITE_DAYS))
    db.add(inv)
    db.commit()
    return {"code": inv.code, "days": INVITE_DAYS, "patient": who.name,
            "url": f"{str(request.base_url).rstrip('/')}/?acompanar={inv.code}"}


@app.post("/api/invitacion/aceptar")
def invite_accept(data: CodeIn, me: Person = Depends(current_person), db: Session = Depends(get_db)):
    patient = _accept_invite(db, me, data.code)
    db.commit()
    return {"patient": {"id": patient.id, "name": patient.name}}


@app.delete("/api/cuidador/{caregiver_id}")
def remove_caregiver(caregiver_id: int, me: Person = Depends(current_person), db: Session = Depends(get_db)):
    """El paciente deja de compartir sus tomas con ese familiar."""
    cg = db.get(Person, caregiver_id)
    if cg:
        unlink(db, me, cg)
        db.commit()
    return {"ok": True}


class NewPatientIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    timezone: Optional[str] = None


@app.post("/api/acompanar")
def add_patient(data: NewPatientIn, me: Person = Depends(current_person), db: Session = Depends(get_db)):
    """Un familiar prepara el perfil de otra persona (medicamentos incluidos) antes de que ella instale la app."""
    _, token_hash = new_token()  # nadie conoce este token hasta generar el enlace
    p = Person(token_hash=token_hash, name=data.name.strip(), timezone=_valid_tz(data.timezone or me.timezone),
               consent_at=utcnow(), needs_accept=True, prepared_by_id=me.id)
    db.add(p)
    db.flush()
    link(db, p, me)
    db.commit()
    return {"id": p.id, "name": p.name}


@app.post("/api/acompanar/{patient_id}/enlace")
def patient_link(patient_id: int, request: Request, me: Person = Depends(current_person), db: Session = Depends(get_db)):
    """Enlace personal para que la persona abra su app ya configurada. Solo mientras no la haya aceptado."""
    p = _target(db, me, patient_id)
    if p.id == me.id or not p.needs_accept:
        raise HTTPException(400, f"{p.name} ya está usando la app en su teléfono.")
    token, p.token_hash = new_token()
    db.commit()
    return {"url": access_url(str(request.base_url), token), "name": p.name}


@app.delete("/api/acompanar/{patient_id}")
def stop_accompanying(patient_id: int, me: Person = Depends(current_person), db: Session = Depends(get_db)):
    p = _target(db, me, patient_id)
    if p.id != me.id:
        unlink(db, p, me)
        db.commit()
    return {"ok": True}


@app.post("/api/yo/aceptar")
def accept_profile(me: Person = Depends(current_person), db: Session = Depends(get_db)):
    """La persona acepta en su teléfono el perfil que le preparó un familiar.
    Cambia la llave de acceso: el enlace recibido deja de servir (no lo puede usar nadie más)."""
    if me.needs_accept:
        me.needs_accept, me.consent_at = False, utcnow()
        # Las tomas que ya pasaron mientras no tenía la app no cuentan como olvidos
        for d in db.scalars(select(Dose).where(Dose.patient_id == me.id, Dose.status == DoseStatus.pending,
                                               Dose.scheduled_at < utcnow())):
            db.delete(d)
    token, me.token_hash = new_token()
    db.commit()
    return {"token": token, "me": _me_out(db, me)}


# ---------------------------------------------------------------- panel de administración

from app.admin import router as admin_router  # noqa: E402

app.include_router(admin_router)


# ---------------------------------------------------------------- frontend

@app.get("/sw.js", include_in_schema=False)
def service_worker():
    return FileResponse(STATIC / "sw.js", media_type="text/javascript", headers={"Cache-Control": "no-cache"})


@app.get("/manifest.webmanifest", include_in_schema=False)
def manifest():
    return FileResponse(STATIC / "manifest.webmanifest", media_type="application/manifest+json")


@app.get("/admin", include_in_schema=False)
def admin_page():
    return FileResponse(STATIC / "admin.html", headers={"Cache-Control": "no-cache"})


@app.get("/", include_in_schema=False)
def index():
    return FileResponse(STATIC / "index.html", headers={"Cache-Control": "no-cache"})


app.mount("/static", StaticFiles(directory=STATIC), name="static")
