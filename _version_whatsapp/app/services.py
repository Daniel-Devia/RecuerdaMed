"""Dependencias intercambiables (reales, dry-run o falsas en los tests)."""
from __future__ import annotations

from typing import Any, Optional

from app.config import get_settings

_messenger: Any = None
_caller: Any = None
_extractor: Any = None


def messenger():
    global _messenger
    if _messenger is None:
        from app.whatsapp import DryRunWhatsApp, WhatsAppClient
        _messenger = DryRunWhatsApp() if get_settings().dry_run else WhatsAppClient()
    return _messenger


def caller():
    global _caller
    if _caller is None:
        from app.voice import DryRunCaller, TwilioCaller
        _caller = DryRunCaller() if get_settings().dry_run else TwilioCaller()
    return _caller


def extractor():
    global _extractor
    if _extractor is None:
        from app.extraction import ClaudeExtractor
        _extractor = ClaudeExtractor()
    return _extractor


def override(messenger: Optional[Any] = None, caller: Optional[Any] = None, extractor: Optional[Any] = None) -> None:
    global _messenger, _caller, _extractor
    if messenger is not None:
        _messenger = messenger
    if caller is not None:
        _caller = caller
    if extractor is not None:
        _extractor = extractor
