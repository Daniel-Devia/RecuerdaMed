"""API: webhooks de WhatsApp y Twilio + planificador de recordatorios."""
from __future__ import annotations

import hmac
import json
import logging
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone

from dotenv import load_dotenv

load_dotenv()  # el SDK de Anthropic lee ANTHROPIC_API_KEY del entorno

from apscheduler.schedulers.background import BackgroundScheduler  # noqa: E402
from fastapi import BackgroundTasks, FastAPI, HTTPException, Query, Request, Response
from fastapi.responses import PlainTextResponse
from twilio.request_validator import RequestValidator

from app import reminders
from app.config import get_settings
from app.conversation import handle_inbound, parse_webhook
from app.db import SessionLocal, init_db
from app.models import utcnow
from app.models import Dose, DoseStatus
from app.voice import dose_token, twiml_message, twiml_reminder
from app.whatsapp import verify_signature

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("recuerdamed")


def _run_tick():
    with SessionLocal() as db:
        stats = reminders.tick(db)
        if any(stats.values()):
            log.info("tick %s", stats)


def _run_refill():
    with SessionLocal() as db:
        reminders.daily_refill(db)


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    scheduler = BackgroundScheduler(timezone="UTC")
    scheduler.add_job(_run_tick, "interval", seconds=60, id="tick", max_instances=1, coalesce=True)
    scheduler.add_job(_run_refill, "interval", hours=6, id="refill", next_run_time=datetime.now(timezone.utc))
    scheduler.start()
    yield
    scheduler.shutdown(wait=False)


app = FastAPI(title="RecuerdaMed", lifespan=lifespan)


@app.get("/health")
def health():
    return {"ok": True}


# ---------------------------------------------------------------- WhatsApp

@app.get("/webhooks/whatsapp")
def whatsapp_verify(
    mode: str = Query(alias="hub.mode", default=""),
    token: str = Query(alias="hub.verify_token", default=""),
    challenge: str = Query(alias="hub.challenge", default=""),
):
    if mode == "subscribe" and hmac.compare_digest(token, get_settings().whatsapp_verify_token):
        return PlainTextResponse(challenge)
    raise HTTPException(403)


def _process_messages(payload: dict) -> None:
    for msg in parse_webhook(payload):
        with SessionLocal() as db:
            try:
                handle_inbound(db, msg)
            except Exception:
                log.exception("Error procesando mensaje %s", msg.id)


@app.post("/webhooks/whatsapp")
async def whatsapp_webhook(request: Request, background: BackgroundTasks):
    body = await request.body()
    s = get_settings()
    if s.validate_signatures and not verify_signature(body, request.headers.get("X-Hub-Signature-256"), s.whatsapp_app_secret):
        raise HTTPException(401, "firma inválida")
    # Respondemos 200 de inmediato; leer una receta puede tardar varios segundos.
    background.add_task(_process_messages, json.loads(body))
    return {"ok": True}


# ---------------------------------------------------------------- Twilio Voice

async def _check_twilio(request: Request, dose_id: int, t: str) -> dict:
    form = dict(await request.form())
    if not hmac.compare_digest(t, dose_token(dose_id)):
        raise HTTPException(403)
    s = get_settings()
    if s.validate_signatures and not s.dry_run:
        url = s.public_base_url.rstrip("/") + request.url.path + (f"?{request.url.query}" if request.url.query else "")
        if not RequestValidator(s.twilio_auth_token).validate(url, form, request.headers.get("X-Twilio-Signature", "")):
            raise HTTPException(403)
    return form


def _xml(content: str) -> Response:
    return Response(content=content, media_type="application/xml")


@app.post("/voice/dose/{dose_id}")
async def voice_dose(dose_id: int, request: Request, t: str = "", a: int = 1):
    form = await _check_twilio(request, dose_id, t)
    if form.get("AnsweredBy", "").startswith("machine"):
        return _xml(twiml_message("Hola, le llamamos de RecuerdaMed para recordarle su medicamento. "
                                  "Por favor revise su WhatsApp."))
    with SessionLocal() as db:
        dose = db.get(Dose, dose_id)
        if not dose or dose.status == DoseStatus.taken:
            return _xml(twiml_message("Esta toma ya fue registrada. Gracias."))
        m = dose.medication
        return _xml(twiml_reminder(dose.patient.name or "", f"{m.name}, {m.dose}", dose_id, attempt=a))


@app.post("/voice/dose/{dose_id}/gather")
async def voice_gather(dose_id: int, request: Request, t: str = "", a: int = 1):
    form = await _check_twilio(request, dose_id, t)
    digit = form.get("Digits", "")
    with SessionLocal() as db:
        dose = db.get(Dose, dose_id)
        if not dose:
            return _xml(twiml_message("Gracias."))
        now = utcnow()
        if digit == "1":
            dose.status, dose.taken_at, dose.confirmed_via = DoseStatus.taken, now, "llamada"
            db.commit()
            return _xml(twiml_message("Perfecto, registramos su toma. ¡Que tenga un buen día!"))
        if digit == "2":
            minutes = get_settings().snooze_minutes
            dose.status, dose.snooze_until = DoseStatus.pending, now + timedelta(minutes=minutes)
            db.commit()
            return _xml(twiml_message(f"De acuerdo, le recordaremos en {minutes} minutos. Hasta luego."))
    return _xml(twiml_reminder("", "su medicamento", dose_id, attempt=a + 1))
