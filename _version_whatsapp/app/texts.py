"""Textos del bot (español neutro / Colombia)."""
from __future__ import annotations

from app.extraction import PrescriptionExtraction
from app.scheduling import derive_times

CONSENT = (
    "👋 ¡Hola! Soy *RecuerdaMed*. Te ayudo a no olvidar tus medicamentos: me envías una foto de la "
    "fórmula médica y te aviso por WhatsApp (y por llamada si no respondes) cuando toque cada toma.\n\n"
    "Para hacerlo necesito tratar datos de salud (tus medicamentos y horarios). La foto no se guarda: "
    "solo los datos extraídos, que puedes borrar cuando quieras escribiendo *BORRAR*. "
    "Tratamiento según la Ley 1581 de 2012 (Habeas Data).\n\n"
    "⚠️ RecuerdaMed no reemplaza a tu médico ni farmacéutico.\n\n¿Aceptas?"
)

HELP = (
    "📋 *Cómo usar RecuerdaMed*\n"
    "• Envía una *foto* de la fórmula o de las indicaciones.\n"
    "• *HOY*: ver las tomas de hoy.\n"
    "• *MEDICAMENTOS*: ver tratamientos activos.\n"
    "• *CUIDADOR +57 300 123 4567*: añadir a un familiar que reciba alertas si no confirmas una toma.\n"
    "• *LISTO*: confirmar la última toma.\n"
    "• *PAUSAR*: detener todos los recordatorios.\n"
    "• *BORRAR*: eliminar tus datos."
)

EXTRACTION_FAILED = (
    "😕 No pude leer la receta. Intenta con una foto más nítida, con buena luz y sin reflejos, "
    "o escribe las indicaciones (p. ej. «Amoxicilina 500 mg cada 8 horas por 7 días»)."
)

NOT_A_PRESCRIPTION = "🤔 No parece una receta ni indicaciones de medicamentos. ¿Puedes enviar otra foto?"


def extraction_summary(ex: PrescriptionExtraction, patient_label: str) -> str:
    lines = [f"📝 Esto es lo que entendí de la receta de *{patient_label}*:\n"]
    for i, m in enumerate(ex.medications, 1):
        times = derive_times(m)
        if m.as_needed:
            when = "solo si lo necesita (sin recordatorios)"
        elif times:
            when = "a las " + ", ".join(times)
        else:
            when = "⚠️ sin horario claro (no se programará)"
        dur = f" durante {m.duration_days} días" if m.duration_days else ""
        flag = " ⚠️ _revisar_" if m.confidence == "baja" else ""
        lines.append(f"*{i}. {m.name}* — {m.dose}\n    🕒 {when}{dur}{flag}")
        if m.instructions:
            lines.append(f"    ℹ️ {m.instructions}")
    if ex.unreadable_parts:
        lines.append("\n❓ No pude leer: " + "; ".join(ex.unreadable_parts))
    if ex.notes:
        lines.append(f"\n💬 {ex.notes}")
    lines.append("\n¿Está todo correcto? Si algo no coincide, pulsa *Corregir* y escríbeme el cambio.")
    return "\n".join(lines)[:1024]
