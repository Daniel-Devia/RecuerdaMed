"""Lógica conversacional del bot de WhatsApp."""
from __future__ import annotations

import logging
import re
import unicodedata
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import List, Optional

from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from app import services, texts
from app.config import get_settings
from app.extraction import ExtractionError, PrescriptionExtraction
from app.models import utcnow
from app.models import (
    ConvState, Dose, DoseStatus, Medication, Person, Prescription, PrescriptionStatus, ProcessedMessage,
)
from app.scheduling import activate_prescription, local_today, to_utc_naive, utc_to_local_str

log = logging.getLogger(__name__)

SUPPORTED_MEDIA = {"image/jpeg", "image/png", "image/webp", "image/gif", "application/pdf"}


@dataclass
class Inbound:
    id: str
    phone: str
    type: str  # text | image | document | button
    profile_name: Optional[str] = None
    text: str = ""
    media_id: Optional[str] = None
    mime: Optional[str] = None
    button_id: Optional[str] = None


def parse_webhook(payload: dict) -> List[Inbound]:
    """Extrae los mensajes entrantes del JSON del webhook de Meta."""
    out: List[Inbound] = []
    for entry in payload.get("entry", []):
        for change in entry.get("changes", []):
            value = change.get("value", {})
            names = {c.get("wa_id"): c.get("profile", {}).get("name") for c in value.get("contacts", [])}
            for m in value.get("messages", []):
                msg = Inbound(id=m["id"], phone=m["from"], type=m.get("type", ""), profile_name=names.get(m["from"]))
                if msg.type == "text":
                    msg.text = m["text"]["body"]
                elif msg.type in ("image", "document"):
                    media = m[msg.type]
                    msg.media_id, msg.mime = media["id"], media.get("mime_type", "").split(";")[0]
                    msg.text = media.get("caption", "")
                elif msg.type == "interactive":
                    reply = m["interactive"].get("button_reply") or m["interactive"].get("list_reply") or {}
                    msg.type, msg.button_id, msg.text = "button", reply.get("id"), reply.get("title", "")
                elif msg.type == "button":  # respuesta rápida de plantilla
                    msg.button_id, msg.text = m["button"].get("payload"), m["button"].get("text", "")
                out.append(msg)
    return out


def _norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode()
    return s.strip().lower()


def normalize_phone(raw: str, default_country: str = "57") -> Optional[str]:
    digits = re.sub(r"\D", "", raw)
    if len(digits) == 10 and digits.startswith("3"):  # celular colombiano sin indicativo
        digits = default_country + digits
    return digits if 11 <= len(digits) <= 15 else None


def get_or_create_person(db: Session, phone: str, name: Optional[str] = None) -> Person:
    person = db.scalar(select(Person).where(Person.phone == phone))
    if person is None:
        person = Person(phone=phone, name=name, timezone=get_settings().default_timezone)
        db.add(person)
        db.flush()
    elif name and not person.name:
        person.name = name
    return person


def can_act_for(actor: Person, patient: Person) -> bool:
    return actor.id == patient.id or patient.caregiver_id == actor.id


# ---------------------------------------------------------------- entrada principal

def handle_inbound(db: Session, msg: Inbound, now: Optional[datetime] = None) -> None:
    now = now or utcnow()
    if db.get(ProcessedMessage, msg.id):
        return
    db.add(ProcessedMessage(id=msg.id))
    person = get_or_create_person(db, msg.phone, msg.profile_name)
    person.last_inbound_at = now
    db.flush()
    try:
        _dispatch(db, person, msg, now)
    finally:
        db.commit()


def _dispatch(db: Session, person: Person, msg: Inbound, now: datetime) -> None:
    wa = services.messenger()
    bid = msg.button_id or ""

    # 1. Consentimiento (obligatorio antes de tratar datos de salud)
    if person.consent_at is None:
        if bid == "consent_yes":
            person.consent_at = now
            person.state = ConvState.idle
            wa.send_text(person.phone, "✅ ¡Gracias! " + texts.HELP)
            _announce_caregiver_role(db, person)
            if person.pending_media_id:
                _route_media(db, person, person.pending_media_id, person.pending_media_mime or "image/jpeg")
        elif bid == "consent_no":
            person.state = ConvState.idle
            person.pending_media_id = None
            wa.send_text(person.phone, "Entendido. No guardaremos ningún dato. Si cambias de opinión, escribe *HOLA*.")
        else:
            if msg.type in ("image", "document") and msg.media_id:
                person.pending_media_id, person.pending_media_mime = msg.media_id, msg.mime
            person.state = ConvState.awaiting_consent
            wa.send_buttons(person.phone, texts.CONSENT, [("consent_yes", "Acepto"), ("consent_no", "No acepto")])
        return

    # 2. Botones
    if bid:
        _handle_button(db, person, bid, now)
        return

    # 3. Fotos / PDF
    if msg.type in ("image", "document"):
        if (msg.mime or "") not in SUPPORTED_MEDIA:
            wa.send_text(person.phone, "Solo puedo leer fotos (JPG/PNG) o PDF de la receta.")
            return
        _route_media(db, person, msg.media_id, msg.mime)
        return

    # 4. Texto
    if msg.type == "text":
        _handle_text(db, person, msg.text, now)
        return

    wa.send_text(person.phone, texts.HELP)


# ---------------------------------------------------------------- recetas

def _patients_of(db: Session, caregiver: Person) -> List[Person]:
    return list(db.scalars(select(Person).where(Person.caregiver_id == caregiver.id).order_by(Person.id)))


def _route_media(db: Session, person: Person, media_id: str, mime: str) -> None:
    """Si la persona cuida a alguien, pregunta para quién es la receta."""
    patients = _patients_of(db, person)
    if not patients:
        person.pending_media_id = None
        _process_media(db, uploader=person, patient=person, media_id=media_id, mime=mime)
        return
    person.pending_media_id, person.pending_media_mime = media_id, mime
    person.state = ConvState.awaiting_patient_choice
    buttons = [("for:self", "Para mí")] + [(f"for:{p.id}", p.display_name[:20]) for p in patients[:2]]
    services.messenger().send_buttons(person.phone, "¿Para quién es esta receta?", buttons)


def _process_media(db: Session, uploader: Person, patient: Person, media_id: str, mime: str) -> None:
    wa = services.messenger()
    wa.send_text(uploader.phone, "📸 Recibí la foto. La estoy leyendo, dame unos segundos…")
    try:
        data, real_mime = wa.download_media(media_id)
        extraction = services.extractor().extract(data, real_mime or mime)
    except ExtractionError as e:
        log.warning("Extracción fallida: %s", e)
        wa.send_text(uploader.phone, texts.EXTRACTION_FAILED)
        return
    except Exception:
        log.exception("Error descargando/procesando media")
        wa.send_text(uploader.phone, texts.EXTRACTION_FAILED)
        return
    _present_extraction(db, uploader, patient, extraction)


def _present_extraction(db: Session, uploader: Person, patient: Person, ex: PrescriptionExtraction,
                        rx: Optional[Prescription] = None) -> None:
    wa = services.messenger()
    if not ex.is_prescription or not ex.medications:
        uploader.state = ConvState.idle
        wa.send_text(uploader.phone, texts.NOT_A_PRESCRIPTION)
        return
    if rx is None:
        rx = Prescription(patient_id=patient.id, uploaded_by_id=uploader.id)
        db.add(rx)
    rx.extracted = ex.model_dump()
    db.flush()
    uploader.state = ConvState.awaiting_confirmation
    uploader.pending_prescription_id = rx.id
    label = "ti" if patient.id == uploader.id else patient.display_name
    wa.send_text(uploader.phone, texts.extraction_summary(ex, label))
    wa.send_buttons(uploader.phone, "¿Programo estos recordatorios?",
                    [(f"rx_ok:{rx.id}", "✅ Confirmar"), (f"rx_fix:{rx.id}", "✏️ Corregir"), (f"rx_no:{rx.id}", "❌ Cancelar")])


def _confirm_prescription(db: Session, person: Person, rx: Prescription, now: datetime) -> None:
    wa = services.messenger()
    meds = activate_prescription(db, rx, now_utc=now)
    rx.status = PrescriptionStatus.active
    person.state, person.pending_prescription_id = ConvState.idle, None
    db.flush()
    if not meds:
        wa.send_text(person.phone, "No había medicamentos con horario fijo, así que no programé recordatorios.")
        return
    nxt = db.scalar(select(Dose).where(Dose.patient_id == rx.patient_id, Dose.status == DoseStatus.pending)
                    .order_by(Dose.scheduled_at))
    lines = [f"✅ Listo. Programé {len(meds)} medicamento(s)."]
    if nxt:
        lines.append(f"Próxima toma: *{nxt.medication.name}* a las {utc_to_local_str(nxt.scheduled_at, rx.patient.timezone)}.")
    if rx.patient_id != person.id:
        lines.append(f"Los avisos le llegarán a {rx.patient.display_name}; si no confirma, te avisaré a ti.")
    elif not person.caregiver_id:
        lines.append("💡 Puedes añadir a un familiar para que reciba alertas: escribe *CUIDADOR* y su número.")
    wa.send_text(person.phone, "\n".join(lines))


# ---------------------------------------------------------------- botones

def _handle_button(db: Session, person: Person, bid: str, now: datetime) -> None:
    wa = services.messenger()
    action, _, arg = bid.partition(":")

    if action in ("taken", "snooze"):
        dose = db.get(Dose, int(arg)) if arg.isdigit() else None
        if not dose or not can_act_for(person, dose.patient):
            return
        if action == "taken":
            _mark_taken(dose, now, "whatsapp")
            wa.send_text(person.phone, f"✅ ¡Muy bien! Registré la toma de {dose.medication.name}.")
        elif dose.status != DoseStatus.taken:
            minutes = get_settings().snooze_minutes
            dose.status, dose.snooze_until = DoseStatus.pending, now + timedelta(minutes=minutes)
            wa.send_text(person.phone, f"⏰ De acuerdo, te lo recuerdo en {minutes} minutos.")
        return

    if action in ("rx_ok", "rx_fix", "rx_no"):
        rx = db.get(Prescription, int(arg)) if arg.isdigit() else None
        if not rx or rx.uploaded_by_id != person.id or rx.status != PrescriptionStatus.pending:
            wa.send_text(person.phone, "Esa receta ya fue procesada.")
            return
        if action == "rx_ok":
            _confirm_prescription(db, person, rx, now)
        elif action == "rx_fix":
            person.state, person.pending_prescription_id = ConvState.awaiting_correction, rx.id
            wa.send_text(person.phone, "✏️ Escríbeme qué hay que corregir. Por ejemplo: «el losartán es a las 9 de la noche» "
                                       "o «la amoxicilina es por 10 días».")
        else:
            rx.status = PrescriptionStatus.rejected
            person.state, person.pending_prescription_id = ConvState.idle, None
            wa.send_text(person.phone, "❌ Cancelado. Puedes enviar otra foto cuando quieras.")
        return

    if action == "for" and person.state == ConvState.awaiting_patient_choice and person.pending_media_id:
        patient = person if arg == "self" else db.get(Person, int(arg)) if arg.isdigit() else None
        if not patient or not can_act_for(person, patient):
            return
        media_id, mime = person.pending_media_id, person.pending_media_mime or "image/jpeg"
        person.pending_media_id, person.state = None, ConvState.idle
        _process_media(db, uploader=person, patient=patient, media_id=media_id, mime=mime)
        return

    if action == "delete_yes":
        _delete_person_data(db, person)
        wa.send_text(person.phone, "🗑️ Eliminamos todos tus datos. Gracias por usar RecuerdaMed.")
        return
    if action == "delete_no":
        wa.send_text(person.phone, "Perfecto, no se borró nada.")


def _mark_taken(dose: Dose, now: datetime, via: str) -> None:
    if dose.status != DoseStatus.taken:
        dose.status, dose.taken_at, dose.confirmed_via, dose.snooze_until = DoseStatus.taken, now, via, None


# ---------------------------------------------------------------- texto

def _handle_text(db: Session, person: Person, raw: str, now: datetime) -> None:
    wa = services.messenger()
    text = _norm(raw)

    if person.state == ConvState.awaiting_correction and person.pending_prescription_id:
        rx = db.get(Prescription, person.pending_prescription_id)
        wa.send_text(person.phone, "✏️ Aplicando la corrección…")
        try:
            ex = services.extractor().correct(PrescriptionExtraction.model_validate(rx.extracted), raw)
        except ExtractionError:
            wa.send_text(person.phone, "No pude aplicar la corrección. Intenta escribirla de otra forma.")
            return
        _present_extraction(db, person, rx.patient, ex, rx=rx)
        return

    first = text.split(" ", 1)[0] if text else ""

    if first in ("hola", "ayuda", "menu", "inicio", "?"):
        wa.send_text(person.phone, texts.HELP)
    elif first in ("listo", "tomada", "tomado", "ya", "si", "ok"):
        dose = db.scalar(select(Dose).where(
            Dose.patient_id == person.id,
            Dose.status.in_([DoseStatus.notified, DoseStatus.called, DoseStatus.missed]),
            Dose.scheduled_at >= now - timedelta(hours=6),
        ).order_by(Dose.scheduled_at.desc()))
        if dose:
            _mark_taken(dose, now, "whatsapp")
            wa.send_text(person.phone, f"✅ Registré la toma de {dose.medication.name}.")
        else:
            wa.send_text(person.phone, "No tienes tomas pendientes de confirmar ahora mismo.")
    elif first == "hoy":
        wa.send_text(person.phone, _today_summary(db, person, now))
    elif first in ("medicamentos", "tratamientos", "meds"):
        wa.send_text(person.phone, _meds_summary(db, person))
    elif first == "cuidador":
        _set_caregiver(db, person, raw)
    elif first == "paciente":
        _add_patient(db, person, raw, now)
    elif first in ("pausar", "parar", "stop"):
        person.opted_out = True
        wa.send_text(person.phone, "⏸️ Pausé todos tus recordatorios. Escribe *REACTIVAR* para volver a recibirlos.")
    elif first == "reactivar":
        person.opted_out = False
        wa.send_text(person.phone, "▶️ Recordatorios reactivados.")
    elif first == "borrar":
        wa.send_buttons(person.phone, "¿Seguro que quieres borrar todos tus datos y recordatorios? No se puede deshacer.",
                        [("delete_yes", "Sí, borrar todo"), ("delete_no", "No")])
    elif len(text) > 15 and re.search(r"\d", text):
        # Parece una indicación escrita: "Losartán 50 mg cada 12 horas"
        wa.send_text(person.phone, "📝 Leyendo tus indicaciones…")
        try:
            ex = services.extractor().extract_text(raw)
        except ExtractionError:
            wa.send_text(person.phone, texts.EXTRACTION_FAILED)
            return
        _present_extraction(db, person, person, ex)
    else:
        wa.send_text(person.phone, texts.HELP)


def _today_summary(db: Session, person: Person, now: datetime) -> str:
    day = local_today(person, now)
    start, end = to_utc_naive(day, "00:00", person.timezone), to_utc_naive(day, "23:59", person.timezone)
    doses = db.scalars(select(Dose).where(Dose.patient_id == person.id, Dose.scheduled_at.between(start, end))
                       .order_by(Dose.scheduled_at)).all()
    if not doses:
        return "Hoy no tienes tomas programadas."
    icon = {DoseStatus.taken: "✅", DoseStatus.missed: "❌", DoseStatus.pending: "🕒",
            DoseStatus.notified: "🔔", DoseStatus.called: "📞"}
    lines = ["📅 *Tus tomas de hoy*"]
    for d in doses:
        lines.append(f"{icon[d.status]} {utc_to_local_str(d.scheduled_at, person.timezone)} — {d.medication.name} ({d.medication.dose})")
    return "\n".join(lines)


def _meds_summary(db: Session, person: Person) -> str:
    meds = db.scalars(select(Medication).where(Medication.patient_id == person.id, Medication.active.is_(True))).all()
    if not meds:
        return "No tienes tratamientos activos. Envíame una foto de tu receta para empezar."
    lines = ["💊 *Tratamientos activos*"]
    for m in meds:
        until = f" hasta el {m.end_date:%d/%m}" if m.end_date else ""
        lines.append(f"• {m.name} — {m.dose}, a las {', '.join(m.times)}{until}")
    return "\n".join(lines)


def _set_caregiver(db: Session, patient: Person, raw: str) -> None:
    wa = services.messenger()
    phone = normalize_phone(raw.split(" ", 1)[1] if " " in raw else "")
    if not phone or phone == patient.phone:
        wa.send_text(patient.phone, "Escribe el número así: *CUIDADOR +57 300 123 4567*")
        return
    caregiver = get_or_create_person(db, phone)
    patient.caregiver_id = caregiver.id
    msg = f"👥 Listo, +{phone} será tu cuidador y recibirá una alerta si no confirmas una toma."
    if caregiver.consent_at is None:
        msg += " Pídele que escriba *HOLA* a este número para activar sus alertas."
    wa.send_text(patient.phone, msg)


def _add_patient(db: Session, caregiver: Person, raw: str, now: datetime) -> None:
    """PACIENTE +57 300 123 4567 Nombre — el cuidador da de alta a la persona que cuida."""
    wa = services.messenger()
    rest = raw.split(" ", 1)[1] if " " in raw else ""
    m = re.match(r"\s*([+\d][\d\s\-]{8,})\s*(.*)$", rest)
    phone = normalize_phone(m.group(1)) if m else None
    if not phone or phone == caregiver.phone:
        wa.send_text(caregiver.phone, "Escribe: *PACIENTE +57 300 123 4567 Nombre*")
        return
    patient = get_or_create_person(db, phone, (m.group(2) or "").strip() or None)
    if patient.caregiver_id and patient.caregiver_id != caregiver.id:
        wa.send_text(caregiver.phone, "Esa persona ya tiene otro cuidador registrado.")
        return
    patient.caregiver_id = caregiver.id
    if patient.consent_at is None:
        # El cuidador declara tener autorización del paciente (o ser su representante).
        patient.consent_at = now
    wa.send_text(caregiver.phone, f"👥 Añadí a {patient.display_name}. Ahora, cuando envíes una foto, "
                                  "te preguntaré si la receta es para ti o para esta persona.")


def _announce_caregiver_role(db: Session, person: Person) -> None:
    patients = _patients_of(db, person)
    if patients:
        names = ", ".join(p.display_name for p in patients)
        services.messenger().send_text(person.phone, f"👥 Eres cuidador de {names}. Te avisaré si no confirman una toma.")


def _delete_person_data(db: Session, person: Person) -> None:
    """Borra los datos de salud de la persona. Las recetas que subió para otros pacientes se conservan."""
    pid = person.id
    db.execute(update(Prescription).where(Prescription.uploaded_by_id == pid, Prescription.patient_id != pid)
               .values(uploaded_by_id=Prescription.patient_id))
    own_rx = select(Prescription.id).where(Prescription.patient_id == pid)
    db.execute(update(Person).where(Person.pending_prescription_id.in_(own_rx)).values(pending_prescription_id=None))
    db.execute(delete(Dose).where(Dose.patient_id == pid))
    db.execute(delete(Medication).where(Medication.patient_id == pid))
    db.execute(delete(Prescription).where(Prescription.patient_id == pid))
    db.execute(update(Person).where(Person.caregiver_id == pid).values(caregiver_id=None))
    db.delete(person)
