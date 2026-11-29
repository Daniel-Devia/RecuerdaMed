from datetime import datetime, timedelta

from sqlalchemy import select

from app import push, reminders
from app.models import Dose, DoseStatus
from app.scheduling import create_medication
from tests.conftest import register

# 27/11/2026 10:00 en Bogotá = 15:00 UTC
NOW = datetime(2026, 11, 27, 15, 0)


def add_med(db, person_id, times=("16:00",), days=None):
    from app.models import Person
    p = db.get(Person, person_id)
    med = create_medication(db, p, "Losartán 50 mg", list(times), days, notes="con comida", now_utc=NOW)
    db.commit()
    return med


def first_dose(db):
    return db.scalars(select(Dose).order_by(Dose.scheduled_at)).first()


def test_registration_requires_consent(client):
    r = client.post("/api/registro", json={"name": "Rosa", "consent": False})
    assert r.status_code == 400


def test_unauthenticated_rejected(client):
    assert client.get("/api/yo").status_code == 401
    assert client.get("/api/yo", headers={"Authorization": "Bearer nope"}).status_code == 401


def test_add_medication_and_today(client):
    h, me = register(client, "Rosa")
    r = client.post("/api/medicamentos", headers=h, json={"name": "Metformina 850 mg", "times": ["23:59", "08:00"], "days": 7})
    assert r.status_code == 200
    meds = client.get("/api/medicamentos", headers=h).json()
    assert meds[0]["times"] == ["08:00", "23:59"]
    assert client.get("/api/hoy", headers=h).status_code == 200
    bad = client.post("/api/medicamentos", headers=h, json={"name": "X", "times": ["25:00"]})
    assert bad.status_code == 422


def test_doses_generated_for_duration(db, client):
    h, me = register(client, "Rosa")
    med = add_med(db, me["id"], times=("08:00", "20:00"), days=2)
    doses = db.scalars(select(Dose).where(Dose.medication_id == med.id).order_by(Dose.scheduled_at)).all()
    # Son las 10:00: hoy solo queda la de 20:00; mañana (último día) 08:00 y 20:00
    assert [d.scheduled_at for d in doses] == [
        datetime(2026, 11, 28, 1, 0), datetime(2026, 11, 28, 13, 0), datetime(2026, 11, 29, 1, 0)]


def test_cycle_notice_grace_confirm_then_caregiver(db, client, sender):
    h, me = register(client, "Rosa", endpoint="https://push/rosa")
    link = client.post("/api/invitacion", headers=h).json()
    hc, cg = register(client, "Daniel", endpoint="https://push/daniel", invite=link["code"])
    assert [(p["id"], p["name"]) for p in cg["patients"]] == [(me["id"], "Rosa")]

    add_med(db, me["id"])
    dose = first_dose(db)
    t = dose.scheduled_at  # 16:00 Bogotá
    zero = {"notices": 0, "confirmations": 0, "caregiver": 0, "missed": 0}

    # 1. Aviso a la hora
    assert reminders.tick(db, t)["notices"] == 1
    p = sender.to("https://push/rosa")[-1]
    assert p["phase"] == "notice" and "Losartán" in p["body"] and "con comida" in p["body"]
    assert p["actions"][0]["title"].startswith("✅ Tomé Losartán")  # el botón valida cuál

    # 2. Margen de 10 min para tomarla: no molesta
    assert reminders.tick(db, t + timedelta(minutes=9)) == zero

    # 3. Reconfirmación a los 10 min y se repite cada 3 min (3 veces)
    for m in (10, 13, 16):
        assert reminders.tick(db, t + timedelta(minutes=m))["confirmations"] == 1
        assert sender.to("https://push/rosa")[-1]["phase"] == "confirm"
    assert reminders.tick(db, t + timedelta(minutes=18)) == zero
    db.refresh(dose)
    assert dose.status == DoseStatus.confirming

    # 4. Cuidador
    stats = reminders.tick(db, t + timedelta(minutes=19))
    assert stats["caregiver"] == 1
    db.refresh(dose)
    assert dose.status == DoseStatus.missed
    alert = sender.to("https://push/daniel")[-1]
    assert "Rosa no ha confirmado" in alert["title"]
    assert len(sender.to("https://push/rosa")) == 4  # 1 aviso + 3 reconfirmaciones

    # El cuidador puede ver las tomas de Rosa y confirmar desde la notificación
    assert client.get(f"/api/hoy?patient_id={me['id']}", headers=hc).status_code == 200
    r = client.post(f"/api/dosis/{dose.id}/tomada?t={alert['token']}")
    assert r.json()["status"] == "taken"


def test_same_time_meds_grouped_and_validated_one_by_one(db, client, sender):
    h, me = register(client, "Rosa", endpoint="https://push/rosa")
    add_med(db, me["id"], times=("16:00",))
    from app.models import Person
    create_medication(db, db.get(Person, me["id"]), "Metformina 850 mg", ["16:00"], None, now_utc=NOW)
    db.commit()
    t = first_dose(db).scheduled_at
    assert reminders.tick(db, t)["notices"] == 1  # un solo aviso para los dos
    p = sender.to("https://push/rosa")[-1]
    assert "Losartán" in p["body"] and "Metformina" in p["body"] and p["actions"] == []
    ids = [int(x) for x in p["url"].split("=")[1].split(",")]
    assert len(ids) == 2
    # Valida solo uno: el otro sigue pidiendo confirmación
    assert client.post("/api/dosis/confirmar", headers=h, json={"ids": [ids[0]]}).status_code == 200
    reminders.tick(db, t + timedelta(minutes=10))
    db.expire_all()
    statuses = {db.get(Dose, i).status for i in ids}
    assert statuses == {DoseStatus.taken, DoseStatus.confirming}
    assert "Metformina" in sender.to("https://push/rosa")[-1]["body"]
    assert "Losartán" not in sender.to("https://push/rosa")[-1]["body"]


def test_confirm_requires_ownership(db, client):
    h1, rosa = register(client, "Rosa")
    h2, _ = register(client, "Extraño")
    add_med(db, rosa["id"])
    dose = first_dose(db)
    assert client.post("/api/dosis/confirmar", headers=h2, json={"ids": [dose.id]}).status_code == 403
    assert client.post("/api/dosis/posponer", headers=h2, json={"ids": [dose.id]}).status_code == 403


def test_taken_from_notification_stops_reminders(db, client, sender):
    h, me = register(client, "Rosa", endpoint="https://push/rosa")
    add_med(db, me["id"])
    dose = first_dose(db)
    reminders.tick(db, dose.scheduled_at)
    token = sender.to("https://push/rosa")[-1]["token"]
    assert client.post(f"/api/dosis/{dose.id}/tomada?t={token}").status_code == 200
    db.expire_all()
    assert reminders.tick(db, dose.scheduled_at + timedelta(minutes=10))["confirmations"] == 0


def test_bad_action_token_rejected(db, client):
    h, me = register(client, "Rosa")
    add_med(db, me["id"])
    dose = first_dose(db)
    assert client.post(f"/api/dosis/{dose.id}/tomada?t=falso").status_code == 401


def test_snooze(db, client, sender):
    h, me = register(client, "Rosa", endpoint="https://push/rosa")
    add_med(db, me["id"])
    dose = first_dose(db)
    t = dose.scheduled_at
    reminders.tick(db, t)
    client.post(f"/api/dosis/{dose.id}/posponer", headers=h)
    db.expire_all()
    # snooze_until se calcula con el reloj real; lo fijamos para la prueba
    dose = db.get(Dose, dose.id)
    dose.snooze_until = t + timedelta(minutes=10)
    db.commit()
    assert reminders.tick(db, t + timedelta(minutes=5))["notices"] == 0
    assert reminders.tick(db, t + timedelta(minutes=10))["notices"] == 1


def test_other_people_cannot_touch_my_data(db, client):
    h1, rosa = register(client, "Rosa")
    h2, _ = register(client, "Extraño")
    add_med(db, rosa["id"])
    dose = first_dose(db)
    assert client.get(f"/api/hoy?patient_id={rosa['id']}", headers=h2).status_code == 403
    assert client.post(f"/api/dosis/{dose.id}/tomada", headers=h2).status_code == 403
    med_id = client.get("/api/medicamentos", headers=h1).json()[0]["id"]
    assert client.delete(f"/api/medicamentos/{med_id}", headers=h2).status_code == 403


def test_paused_person_gets_no_reminders(db, client, sender):
    h, me = register(client, "Rosa", endpoint="https://push/rosa")
    add_med(db, me["id"])
    client.patch("/api/yo", headers=h, json={"paused": True})
    db.expire_all()
    assert reminders.tick(db, first_dose(db).scheduled_at)["notices"] == 0


def test_stale_dose_marked_missed(db, client, sender):
    h, me = register(client, "Rosa", endpoint="https://push/rosa")
    add_med(db, me["id"])
    dose = first_dose(db)
    assert reminders.tick(db, dose.scheduled_at + timedelta(hours=3))["missed"] >= 1
    assert sender.sent == []


def test_expired_subscription_removed(db, client, sender):
    h, me = register(client, "Rosa", endpoint="https://push/rosa")
    sender.gone.add("https://push/rosa")
    add_med(db, me["id"])
    reminders.tick(db, first_dose(db).scheduled_at)
    assert client.get("/api/yo", headers=h).json()["devices"] == 0


def test_family_invite_works_for_several_relatives_and_expires(db, client):
    h, rosa = register(client, "Rosa")
    code = client.post("/api/invitacion", headers=h).json()["code"]
    _, hija = register(client, "Hija", invite=code)
    _, hijo = register(client, "Hijo", invite=code)  # el mismo enlace sirve para varios familiares
    me = client.get("/api/yo", headers=h).json()
    assert sorted(c["name"] for c in me["caregivers"]) == ["Hija", "Hijo"]
    # Caduca a los 7 días
    from app.models import Invite
    inv = db.get(Invite, code)
    inv.expires_at = NOW - timedelta(days=1)
    db.commit()
    r = client.post("/api/registro", json={"name": "Tarde", "invite": code})
    assert r.status_code == 404


def test_delete_account(db, client):
    h, me = register(client, "Rosa", endpoint="https://push/rosa")
    add_med(db, me["id"])
    assert client.delete("/api/yo", headers=h).status_code == 200
    assert client.get("/api/yo", headers=h).status_code == 401
    db.expire_all()
    assert db.scalar(select(Dose)) is None


def test_frontend_served(client):
    assert "RecuerdaDoc" in client.get("/").text
    assert client.get("/sw.js").headers["content-type"].startswith("text/javascript")
    assert client.get("/manifest.webmanifest").status_code == 200
    assert client.get("/static/icons/icon-192.png").status_code == 200


def test_action_token_is_stable():
    assert push.check_action_token(5, push.action_token(5))
    assert not push.check_action_token(6, push.action_token(5))
