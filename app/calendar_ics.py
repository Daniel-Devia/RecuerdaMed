"""Exporta los medicamentos como eventos de calendario (.ics) con alarma.

Es la alerta que funciona sin internet: una vez importados, el calendario del teléfono
avisa a cada hora aunque la app esté cerrada o el servidor caído.

Se usan horas "flotantes" (sin zona horaria): 08:00 significa las 08:00 del teléfono,
que es justo lo que se quiere con un medicamento.
"""
from __future__ import annotations

import hashlib
from datetime import datetime
from typing import Iterable, List, Optional

from app.models import Medication, utcnow

PRODID = "-//RecuerdaMed//Recordatorios//ES"


def meds_signature(meds: Iterable[Medication]) -> str:
    """Huella de los medicamentos activos: si cambia, el calendario del teléfono quedó desactualizado."""
    parts = sorted(f"{m.id}:{','.join(m.times)}:{m.end_date}:{m.name}" for m in meds)
    return hashlib.sha256("|".join(parts).encode()).hexdigest()[:32]


def calendar_status(saved: Optional[str], meds: List[Medication]) -> str:
    """ok · stale (desactualizado) · none (nunca agregado) · empty (sin medicamentos)."""
    if not meds:
        return "empty"
    if not saved:
        return "none"
    return "ok" if saved == meds_signature(meds) else "stale"


def _escape(text: str) -> str:
    return (text.replace("\\", "\\\\").replace(";", r"\;").replace(",", r"\,")
            .replace("\r\n", r"\n").replace("\n", r"\n"))


def _fold(line: str) -> str:
    """RFC 5545: líneas de máximo 75 bytes; las siguientes empiezan con un espacio."""
    out, current = [], b""
    for ch in line:
        b = ch.encode("utf-8")
        if len(current) + len(b) > (75 if not out else 74):
            out.append(current.decode("utf-8"))
            current = b""
        current += b
    out.append(current.decode("utf-8"))
    return "\r\n ".join(out)


def build_ics(meds: Iterable[Medication], app_url: str, now: datetime | None = None) -> str:
    stamp = (now or utcnow()).strftime("%Y%m%dT%H%M%SZ")
    lines: List[str] = [
        "BEGIN:VCALENDAR", "VERSION:2.0", f"PRODID:{PRODID}", "CALSCALE:GREGORIAN", "METHOD:PUBLISH",
        "X-WR-CALNAME:RecuerdaMed", "X-WR-CALDESC:Recordatorios de medicamentos",
    ]
    for med in meds:
        desc = (f"{med.notes}\n\n" if med.notes else "") + f"Confirma la toma en RecuerdaMed: {app_url}"
        for hhmm in med.times:
            hh, mm = hhmm.split(":")
            rrule = "RRULE:FREQ=DAILY"
            if med.end_date:
                rrule += f";UNTIL={med.end_date:%Y%m%d}T235959"
            lines += [
                "BEGIN:VEVENT",
                f"UID:recuerdamed-med{med.id}-{hh}{mm}@recuerdamed",
                f"DTSTAMP:{stamp}",
                f"DTSTART:{med.start_date:%Y%m%d}T{hh}{mm}00",
                "DURATION:PT15M",
                rrule,
                f"SUMMARY:{_escape('💊 ' + med.name)}",
                f"DESCRIPTION:{_escape(desc)}",
                f"URL:{app_url}",
                "TRANSP:TRANSPARENT",
                "BEGIN:VALARM",
                "ACTION:DISPLAY",
                f"DESCRIPTION:{_escape('Hora de tomar ' + med.name)}",
                "TRIGGER:PT0M",
                "END:VALARM",
                "END:VEVENT",
            ]
    lines.append("END:VCALENDAR")
    return "\r\n".join(_fold(l) for l in lines) + "\r\n"
