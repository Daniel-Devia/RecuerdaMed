"""Notificaciones Web Push (estándar del navegador, sin servicios de pago)."""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import os
import secrets
from functools import lru_cache
from pathlib import Path
from typing import Optional, Tuple

from app.config import get_settings

log = logging.getLogger(__name__)


@lru_cache
def vapid() -> Tuple[object, str]:
    """(clave VAPID, clave pública base64url). Desde la variable VAPID_PRIVATE_KEY o, en local, desde data/."""
    from cryptography.hazmat.primitives import serialization
    from py_vapid import Vapid02

    env_key = get_settings().vapid_private_key.strip()
    if env_key:
        key = Vapid02.from_string(env_key)
    elif os.environ.get("VERCEL"):
        raise RuntimeError("Falta la variable VAPID_PRIVATE_KEY en Vercel (genera con: python -m scripts.generar_claves)")
    else:
        data = Path(get_settings().data_dir)
        data.mkdir(parents=True, exist_ok=True)
        priv_path = data / "vapid_private.pem"
        if priv_path.exists():
            key = Vapid02.from_file(str(priv_path))
        else:
            key = Vapid02()
            key.generate_keys()
            key.save_key(str(priv_path))
            priv_path.chmod(0o600)
    raw = key.public_key.public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    return key, base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def vapid_keys() -> Tuple[object, str]:
    return vapid()


@lru_cache
def _secret() -> bytes:
    env_secret = get_settings().app_secret.strip()
    if env_secret:
        return bytes.fromhex(env_secret)
    if os.environ.get("VERCEL"):
        raise RuntimeError("Falta la variable APP_SECRET en Vercel (genera con: python -m scripts.generar_claves)")
    path = Path(get_settings().data_dir) / "secret.key"
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(secrets.token_hex(32))
        path.chmod(0o600)
    return bytes.fromhex(path.read_text().strip())


def action_token(dose_id: int) -> str:
    """Permite confirmar una toma desde la notificación sin abrir la app."""
    return hmac.new(_secret(), f"dose:{dose_id}".encode(), hashlib.sha256).hexdigest()[:32]


def check_action_token(dose_id: int, token: str) -> bool:
    return hmac.compare_digest(action_token(dose_id), token or "")


def calendar_token(person_id: int) -> str:
    """Enlace de descarga del calendario sin cabecera de sesión (Safari lo abre directamente)."""
    return hmac.new(_secret(), f"cal:{person_id}".encode(), hashlib.sha256).hexdigest()[:32]


class WebPushSender:
    def send(self, subscription: dict, payload: dict) -> bool:
        """Devuelve False si la suscripción ya no existe (hay que borrarla)."""
        from pywebpush import WebPushException, webpush

        key, _ = vapid()
        try:
            webpush(subscription, json.dumps(payload), vapid_private_key=key,
                    vapid_claims={"sub": get_settings().vapid_subject}, ttl=3600, timeout=15,
                    headers={"Urgency": "high"})
            return True
        except WebPushException as e:
            status = getattr(e.response, "status_code", None)
            if status in (404, 410):
                return False
            log.warning("Fallo de push (%s): %s", status, e)
            return True


_sender: Optional[object] = None


def sender():
    global _sender
    if _sender is None:
        _sender = WebPushSender()
    return _sender


def set_sender(s) -> None:
    global _sender
    _sender = s
