from datetime import datetime, timedelta

from sqlalchemy import select

from app import reminders
from app.conversation import Inbound, handle_inbound, normalize_phone, parse_webhook
from app.models import Dose, DoseStatus, Medication, Person

PATIENT = "573001112233"
CAREGIVER = "573004445566"
# 27/11/2026 10:00 en Bogotá = 15:00 UTC
NOW = datetime(2026, 11, 27, 15, 0)
_n = 0


def send(db, phone, now=NOW, **kw):
    global _n
    _n += 1
    handle_inbound(db, Inbound(id=f"wamid.{_n}", phone=phone, **kw), now=now)


def consent(db, phone):
    send(db, phone, type="text", text="hola")
    send(db, phone, type="button", button_id="consent_yes")


def last_buttons(m, phone):
    return [b for b in m.sent if b[0] == "buttons" and b[1] == phone][-1][3]


def test_consent_required_before_processing(db, fakes):
    m, _, _ = fakes
    send(db, PATIENT, type="image", media_id="MEDIA1", mime="image/jpeg")
    assert m.last()[0] == "buttons" and "Acepto" in str(m.last())
    assert db.scalar(select(Medication)) is None
    # Al aceptar, se procesa la foto que había quedado pendiente
    send(db, PATIENT, type="button", button_id="consent_yes")
    assert ("rx_ok" in str(last_buttons(m, PATIENT)))


def test_full_flow_photo_confirm_and_escalation(db, fakes):
    m, caller, _ = fakes
    consent(db, PATIENT)
    send(db, PATIENT, type="text", text="cuidador 300 444 5566")
    consent(db, CAREGIVER)
    assert "Eres cuidador" in m.texts(CAREGIVER)

    send(db, PATIENT, type="image", media_id="MEDIA1", mime="image/jpeg")
    rx_ok = last_buttons(m, PATIENT)[0][0]
    send(db, PATIENT, type="button", button_id=rx_ok)
    assert "Programé 1" in m.texts(PATIENT)

    doses = db.scalars(select(Dose).order_by(Dose.scheduled_at)).all()
    # Cada 8 h (00, 08, 16 hora local). Son las 10:00: hoy quedan 16:00, luego 2 días más completos
    assert len(doses) == 1 + 3 + 3
    first = doses[0]
    assert first.scheduled_at == datetime(2026, 11, 27, 21, 0)  # 16:00 Bogotá

    # Llega la hora -> WhatsApp (el paciente escribió hace poco: mensaje interactivo)
    t = first.scheduled_at
    assert reminders.tick(db, t)["whatsapp"] == 1
    assert f"taken:{first.id}" in str(m.last(PATIENT))
    # 15 min sin respuesta -> llamada
    assert reminders.tick(db, t + timedelta(minutes=15))["calls"] == 1
    assert caller.calls == [(PATIENT, first.id)]
    # 15 min más -> cuidador
    stats = reminders.tick(db, t + timedelta(minutes=30))
    assert stats["caregiver"] == 1 and first.status == DoseStatus.missed
    assert "no ha confirmado" in str(m.last(CAREGIVER))

    # El cuidador puede confirmar desde la alerta
    send(db, CAREGIVER, now=t + timedelta(minutes=31), type="button", button_id=f"taken:{first.id}")
    assert first.status == DoseStatus.taken


def test_taken_button_stops_escalation(db, fakes):
    m, caller, _ = fakes
    consent(db, PATIENT)
    send(db, PATIENT, type="image", media_id="M", mime="image/jpeg")
    send(db, PATIENT, type="button", button_id=last_buttons(m, PATIENT)[0][0])
    dose = db.scalars(select(Dose).order_by(Dose.scheduled_at)).first()
    reminders.tick(db, dose.scheduled_at)
    send(db, PATIENT, now=dose.scheduled_at + timedelta(minutes=2), type="button", button_id=f"taken:{dose.id}")
    assert reminders.tick(db, dose.scheduled_at + timedelta(minutes=20))["calls"] == 0
    assert caller.calls == []


def test_snooze_resends(db, fakes):
    m, _, _ = fakes
    consent(db, PATIENT)
    send(db, PATIENT, type="image", media_id="M", mime="image/jpeg")
    send(db, PATIENT, type="button", button_id=last_buttons(m, PATIENT)[0][0])
    dose = db.scalars(select(Dose).order_by(Dose.scheduled_at)).first()
    t = dose.scheduled_at
    reminders.tick(db, t)
    send(db, PATIENT, now=t + timedelta(minutes=1), type="button", button_id=f"snooze:{dose.id}")
    assert reminders.tick(db, t + timedelta(minutes=5))["whatsapp"] == 0
    assert reminders.tick(db, t + timedelta(minutes=11))["whatsapp"] == 1


def test_template_used_outside_24h_window(db, fakes):
    m, _, _ = fakes
    consent(db, PATIENT)
    send(db, PATIENT, type="image", media_id="M", mime="image/jpeg")
    send(db, PATIENT, type="button", button_id=last_buttons(m, PATIENT)[0][0])
    later = db.scalars(select(Dose).order_by(Dose.scheduled_at.desc())).first()  # dentro de 2 días
    reminders.tick(db, later.scheduled_at - timedelta(hours=49))  # nada aún
    for d in db.scalars(select(Dose).where(Dose.id != later.id)):
        d.status = DoseStatus.taken
    db.commit()
    reminders.tick(db, later.scheduled_at)
    assert m.last(PATIENT)[0] == "template"


def test_correction_flow(db, fakes):
    m, _, extractor = fakes
    consent(db, PATIENT)
    send(db, PATIENT, type="image", media_id="M", mime="image/jpeg")
    rx_fix = last_buttons(m, PATIENT)[1][0]
    send(db, PATIENT, type="button", button_id=rx_fix)
    send(db, PATIENT, type="text", text="es por 10 días")
    assert extractor.corrections == ["es por 10 días"]
    assert "durante 10 días" in m.texts(PATIENT)


def test_caregiver_uploads_for_patient(db, fakes):
    m, _, _ = fakes
    consent(db, CAREGIVER)
    send(db, CAREGIVER, type="text", text="paciente +57 300 111 2233 Abuela Rosa")
    send(db, CAREGIVER, type="image", media_id="M", mime="image/jpeg")
    choices = last_buttons(m, CAREGIVER)
    assert choices[0] == ("for:self", "Para mí") and "Abuela Rosa" in choices[1][1]
    send(db, CAREGIVER, type="button", button_id=choices[1][0])
    send(db, CAREGIVER, type="button", button_id=last_buttons(m, CAREGIVER)[0][0])
    patient = db.scalar(select(Person).where(Person.phone == PATIENT))
    assert db.scalar(select(Dose).where(Dose.patient_id == patient.id)) is not None


def test_duplicate_webhook_ignored(db, fakes):
    m, _, _ = fakes
    handle_inbound(db, Inbound(id="dup", phone=PATIENT, type="text", text="hola"), now=NOW)
    n = len(m.sent)
    handle_inbound(db, Inbound(id="dup", phone=PATIENT, type="text", text="hola"), now=NOW)
    assert len(m.sent) == n


def test_delete_data(db, fakes):
    m, _, _ = fakes
    consent(db, PATIENT)
    send(db, PATIENT, type="image", media_id="M", mime="image/jpeg")
    send(db, PATIENT, type="button", button_id=last_buttons(m, PATIENT)[0][0])
    send(db, PATIENT, type="button", button_id="delete_yes")
    assert db.scalar(select(Person).where(Person.phone == PATIENT)) is None
    assert db.scalar(select(Dose)) is None


def test_parse_webhook_payloads():
    payload = {"entry": [{"changes": [{"value": {
        "contacts": [{"wa_id": PATIENT, "profile": {"name": "Rosa"}}],
        "messages": [
            {"id": "a", "from": PATIENT, "type": "image", "image": {"id": "MID", "mime_type": "image/jpeg"}},
            {"id": "b", "from": PATIENT, "type": "interactive",
             "interactive": {"type": "button_reply", "button_reply": {"id": "taken:5", "title": "Ya"}}},
            {"id": "c", "from": PATIENT, "type": "button", "button": {"payload": "snooze:5", "text": "En 10"}},
        ]}}]}]}
    msgs = parse_webhook(payload)
    assert [(x.type, x.media_id or x.button_id) for x in msgs] == [("image", "MID"), ("button", "taken:5"), ("button", "snooze:5")]
    assert msgs[0].profile_name == "Rosa"


def test_normalize_phone():
    assert normalize_phone("300 111 2233") == "573001112233"
    assert normalize_phone("+52 55 1234 5678") == "525512345678"
    assert normalize_phone("123") is None
