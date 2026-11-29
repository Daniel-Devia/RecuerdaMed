"""Cliente mínimo de WhatsApp Cloud API (Meta Graph API)."""
from __future__ import annotations

import hashlib
import hmac
import logging
from typing import List, Optional, Sequence, Tuple

import httpx

from app.config import get_settings

log = logging.getLogger(__name__)

Button = Tuple[str, str]  # (id, título <= 20 caracteres)


class WhatsAppClient:
    def __init__(self):
        s = get_settings()
        self.base = f"https://graph.facebook.com/{s.whatsapp_api_version}"
        self.phone_number_id = s.whatsapp_phone_number_id
        self.lang = s.whatsapp_template_lang
        self.http = httpx.Client(timeout=30, headers={"Authorization": f"Bearer {s.whatsapp_token}"})

    def _send(self, payload: dict) -> dict:
        payload = {"messaging_product": "whatsapp", **payload}
        r = self.http.post(f"{self.base}/{self.phone_number_id}/messages", json=payload)
        if r.status_code >= 400:
            log.error("WhatsApp error %s: %s", r.status_code, r.text)
            r.raise_for_status()
        return r.json()

    def send_text(self, to: str, text: str) -> None:
        self._send({"to": to, "type": "text", "text": {"body": text[:4096]}})

    def send_buttons(self, to: str, body: str, buttons: Sequence[Button]) -> None:
        self._send({
            "to": to,
            "type": "interactive",
            "interactive": {
                "type": "button",
                "body": {"text": body[:1024]},
                "action": {"buttons": [
                    {"type": "reply", "reply": {"id": bid, "title": title[:20]}} for bid, title in buttons[:3]
                ]},
            },
        })

    def send_template(self, to: str, name: str, params: List[str], button_payloads: Optional[List[str]] = None) -> None:
        components: list = [{"type": "body", "parameters": [{"type": "text", "text": p} for p in params]}]
        for i, payload in enumerate(button_payloads or []):
            components.append({
                "type": "button", "sub_type": "quick_reply", "index": str(i),
                "parameters": [{"type": "payload", "payload": payload}],
            })
        self._send({
            "to": to,
            "type": "template",
            "template": {"name": name, "language": {"code": self.lang}, "components": components},
        })

    def download_media(self, media_id: str) -> Tuple[bytes, str]:
        meta = self.http.get(f"{self.base}/{media_id}")
        meta.raise_for_status()
        info = meta.json()
        content = self.http.get(info["url"])
        content.raise_for_status()
        return content.content, info.get("mime_type", "image/jpeg").split(";")[0]


class DryRunWhatsApp:
    """No envía nada: imprime en el log. Útil en desarrollo sin cuenta de Meta."""

    def send_text(self, to, text):
        log.info("[WA→%s] %s", to, text)

    def send_buttons(self, to, body, buttons):
        log.info("[WA→%s] %s  %s", to, body, [t for _, t in buttons])

    def send_template(self, to, name, params, button_payloads=None):
        log.info("[WA→%s] plantilla %s %s %s", to, name, params, button_payloads)

    def download_media(self, media_id):
        raise RuntimeError("download_media no disponible en dry_run")


def verify_signature(body: bytes, header: Optional[str], app_secret: str) -> bool:
    if not header or not header.startswith("sha256="):
        return False
    expected = hmac.new(app_secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, header.removeprefix("sha256="))
