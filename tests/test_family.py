"""Panel «Familia»: un familiar prepara todo y el paciente solo acepta."""
from datetime import timedelta

from sqlalchemy import select

from app import reminders
from app.models import Dose, DoseStatus, Person, utcnow
from tests.conftest import register


def token_from(url):
    return url.split("acceso=", 1)[1]


def test_prepare_profile_share_link_and_accept(db, client, sender):
    hd, dani = register(client, "Daniel", endpoint="https://push/daniel")
    rosa = client.post("/api/acompanar", headers=hd, json={"name": "Rosa"}).json()
    # Daniel carga los medicamentos de Rosa
    r = client.post("/api/medicamentos", headers=hd, json={"name": "Losartán", "times": ["08:00", "20:00"], "patient_id": rosa["id"]})
    assert r.status_code == 200
    me = client.get("/api/yo", headers=hd).json()
    assert me["patients"][0]["name"] == "Rosa" and me["patients"][0]["needs_accept"] is True

    # Mientras no acepte, no se le envían avisos ni se alerta a la familia
    dose = db.scalars(select(Dose).where(Dose.patient_id == rosa["id"]).order_by(Dose.scheduled_at)).first()
    for m in (0, 10, 13, 16, 19):
        reminders.tick(db, dose.scheduled_at + timedelta(minutes=m))
    assert sender.sent == []

    # Enlace personal → Rosa abre y acepta
    url = client.post(f"/api/acompanar/{rosa['id']}/enlace", headers=hd).json()["url"]
    hr = {"Authorization": f"Bearer {token_from(url)}"}
    yo = client.get("/api/yo", headers=hr).json()
    assert yo["needs_accept"] is True and yo["prepared_by"] == "Daniel"
    acc = client.post("/api/yo/aceptar", headers=hr).json()
    assert acc["me"]["needs_accept"] is False
    # El enlace ya no sirve (la llave cambió): nadie más puede usarlo
    assert client.get("/api/yo", headers=hr).status_code == 401
    hr2 = {"Authorization": f"Bearer {acc['token']}"}
    assert [m["name"] for m in client.get("/api/medicamentos", headers=hr2).json()] == ["Losartán"]
    # Ya aceptado, no se puede volver a generar enlace (cerraría su sesión)
    assert client.post(f"/api/acompanar/{rosa['id']}/enlace", headers=hd).status_code == 400


def test_all_relatives_get_alert_with_context(db, client, sender):
    hr, rosa = register(client, "Rosa", endpoint="https://push/rosa")
    code = client.post("/api/invitacion", headers=hr).json()["code"]
    register(client, "Hija", endpoint="https://push/hija", invite=code)
    register(client, "Hijo", endpoint="https://push/hijo", invite=code)
    client.post("/api/medicamentos", headers=hr, json={"name": "Metformina", "times": ["16:00"]})
    dose = db.scalars(select(Dose).order_by(Dose.scheduled_at)).first()
    for m in (0, 10, 13, 16, 19):
        stats = reminders.tick(db, dose.scheduled_at + timedelta(minutes=m))
    assert stats["caregiver"] == 2
    for ep in ("https://push/hija", "https://push/hijo"):
        body = sender.to(ep)[-1]["body"]
        assert "Metformina" in body and "hace 19 min" in body and "4 avisos" in body


def test_caregiver_can_invite_other_relatives_for_patient(client):
    hd, dani = register(client, "Daniel")
    rosa = client.post("/api/acompanar", headers=hd, json={"name": "Rosa"}).json()
    inv = client.post(f"/api/invitacion?patient_id={rosa['id']}", headers=hd).json()
    assert inv["patient"] == "Rosa" and inv["days"] == 7
    hh, _ = register(client, "Hermana", invite=inv["code"])
    assert client.get(f"/api/hoy?patient_id={rosa['id']}", headers=hh).status_code == 200


def test_stop_accompanying_and_remove_relative(client):
    hr, rosa = register(client, "Rosa")
    code = client.post("/api/invitacion", headers=hr).json()["code"]
    hh, hija = register(client, "Hija", invite=code)
    assert client.delete(f"/api/cuidador/{hija['id']}", headers=hr).status_code == 200
    assert client.get(f"/api/hoy?patient_id={rosa['id']}", headers=hh).status_code == 403
    hh2, hijo = register(client, "Hijo", invite=code)
    assert client.delete(f"/api/acompanar/{rosa['id']}", headers=hh2).status_code == 200
    assert client.get("/api/yo", headers=hr).json()["caregivers"] == []


def test_accept_drops_doses_that_passed_before(db, client):
    hd, _ = register(client, "Daniel")
    rosa = client.post("/api/acompanar", headers=hd, json={"name": "Rosa"}).json()
    client.post("/api/medicamentos", headers=hd, json={"name": "X", "times": ["08:00"], "patient_id": rosa["id"]})
    d = db.scalars(select(Dose).where(Dose.patient_id == rosa["id"])).first()
    d.scheduled_at = utcnow() - timedelta(hours=1)  # una toma que pasó antes de aceptar
    db.commit()
    dose_id = d.id
    url = client.post(f"/api/acompanar/{rosa['id']}/enlace", headers=hd).json()["url"]
    client.post("/api/yo/aceptar", headers={"Authorization": f"Bearer {token_from(url)}"})
    db.expire_all()
    assert db.get(Dose, dose_id) is None


def test_legacy_caregiver_column_migrated(db):
    from app.db import _migrate_caregivers, engine
    from app.models import CareLink
    a = Person(token_hash="a", name="A", consent_at=utcnow())
    b = Person(token_hash="b", name="B", consent_at=utcnow())
    db.add_all([a, b]); db.flush()
    a.caregiver_id = b.id
    db.commit()
    _migrate_caregivers(engine)
    db.expire_all()
    assert db.scalar(select(CareLink).where(CareLink.patient_id == a.id, CareLink.caregiver_id == b.id))
    assert db.get(Person, a.id).caregiver_id is None
