"""Llamadas de recordatorio con Twilio Voice (texto a voz + 'marque 1')."""
from __future__ import annotations

import hashlib
import hmac
import logging

from twilio.rest import Client
from twilio.twiml.voice_response import Gather, VoiceResponse

from app.config import get_settings

log = logging.getLogger(__name__)


def dose_token(dose_id: int) -> str:
    """Token para que solo Twilio (con nuestra URL) pueda confirmar una toma concreta."""
    secret = (get_settings().twilio_auth_token or get_settings().whatsapp_verify_token).encode()
    return hmac.new(secret, f"dose:{dose_id}".encode(), hashlib.sha256).hexdigest()[:32]


class TwilioCaller:
    def __init__(self):
        s = get_settings()
        self.client = Client(s.twilio_account_sid, s.twilio_auth_token)
        self.from_number = s.twilio_from_number
        self.base_url = s.public_base_url.rstrip("/")

    def call_for_dose(self, phone: str, dose_id: int) -> str:
        url = f"{self.base_url}/voice/dose/{dose_id}?t={dose_token(dose_id)}"
        call = self.client.calls.create(
            to=f"+{phone}", from_=self.from_number, url=url, method="POST",
            machine_detection="Enable", timeout=30,
        )
        return call.sid


class DryRunCaller:
    def call_for_dose(self, phone: str, dose_id: int) -> str:
        log.info("[LLAMADA→%s] toma %s", phone, dose_id)
        return "dry-run"


def _say(node, text: str) -> None:
    s = get_settings()
    node.say(text, voice=s.twilio_voice, language=s.twilio_language)


def twiml_reminder(patient_name: str, med_text: str, dose_id: int, attempt: int = 1) -> str:
    vr = VoiceResponse()
    action = f"/voice/dose/{dose_id}/gather?t={dose_token(dose_id)}&a={attempt}"
    gather = Gather(num_digits=1, action=action, method="POST", timeout=8)
    _say(gather, f"Hola {patient_name}. Le llamamos de RecuerdaMed. Es hora de tomar {med_text}.")
    _say(gather, "Si ya lo tomó, marque 1. Si quiere que le recordemos en unos minutos, marque 2.")
    vr.append(gather)
    if attempt < 2:
        vr.redirect(f"/voice/dose/{dose_id}?t={dose_token(dose_id)}&a={attempt + 1}", method="POST")
    else:
        _say(vr, "No recibimos respuesta. Le enviaremos un mensaje. Hasta luego.")
    return str(vr)


def twiml_message(text: str) -> str:
    vr = VoiceResponse()
    _say(vr, text)
    vr.hangup()
    return str(vr)
