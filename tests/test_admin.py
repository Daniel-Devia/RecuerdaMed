from datetime import timedelta

from sqlalchemy import select

from app import reminders
from app.models import Dose
from tests.conftest import register

ADMIN = {"X-Admin-Key": "clave-de-prueba"}


def test_admin_requires_key(client):
    assert client.get("/api/admin/usuarios").status_code == 401
    assert client.get("/api/admin/usuarios", headers={"X-Admin-Key": "mala"}).status_code == 401
    assert client.get("/api/admin/usuarios", headers=ADMIN).json() == []


def test_create_user_and_login_with_access_link(client):
    r = client.post("/api/admin/usuarios", headers=ADMIN, json={"name": "Rosa", "consent": True})
    assert r.status_code == 200
    url = r.json()["access_url"]
    token = url.split("acceso=", 1)[1]
    me = client.get("/api/yo", headers={"Authorization": f"Bearer {token}"}).json()
    assert me["name"] == "Rosa"


def test_create_user_requires_consent(client):
    assert client.post("/api/admin/usuarios", headers=ADMIN, json={"name": "Rosa", "consent": False}).status_code == 400


def test_new_access_link_revokes_old(client):
    r = client.post("/api/admin/usuarios", headers=ADMIN, json={"name": "Rosa", "consent": True}).json()
    old = r["access_url"].split("acceso=")[1]
    new = client.post(f"/api/admin/usuarios/{r['user']['id']}/acceso", headers=ADMIN).json()["access_url"].split("acceso=")[1]
    assert client.get("/api/yo", headers={"Authorization": f"Bearer {old}"}).status_code == 401
    assert client.get("/api/yo", headers={"Authorization": f"Bearer {new}"}).status_code == 200


def test_admin_manages_meds_caregiver_and_sees_adherence(db, client, sender):
    h, rosa = register(client, "Rosa", endpoint="https://push/rosa")
    _, dani = register(client, "Daniel")
    r = client.patch(f"/api/admin/usuarios/{rosa['id']}", headers=ADMIN, json={"add_caregiver_id": dani["id"]})
    assert [c["name"] for c in r.json()["caregivers"]] == ["Daniel"]

    r = client.post(f"/api/admin/usuarios/{rosa['id']}/medicamentos", headers=ADMIN,
                    json={"name": "Losartán", "times": ["00:00", "12:00"], "days": 3})
    assert r.status_code == 200
    # Simulamos que pasa una toma sin confirmar hasta el final de la escalada
    dose = db.scalars(select(Dose).order_by(Dose.scheduled_at)).first()
    for m in (0, 10, 13, 16, 19):
        reminders.tick(db, dose.scheduled_at + timedelta(minutes=m))
    detail = client.get(f"/api/admin/usuarios/{rosa['id']}", headers=ADMIN).json()
    assert detail["meds"][0]["name"] == "Losartán"
    assert detail["devices"] == 1
    assert detail["adherence_7d"] == {"taken": 0, "missed": 1, "pct": 0}
    users = {u["name"]: u for u in client.get("/api/admin/usuarios", headers=ADMIN).json()}
    assert users["Daniel"]["patients"] == ["Rosa"]

    med_id = detail["meds"][0]["id"]
    assert client.delete(f"/api/admin/medicamentos/{med_id}", headers=ADMIN).status_code == 200
    assert client.get(f"/api/admin/usuarios/{rosa['id']}", headers=ADMIN).json()["meds"] == []


def test_cannot_be_own_caregiver(client):
    _, rosa = register(client, "Rosa")
    r = client.patch(f"/api/admin/usuarios/{rosa['id']}", headers=ADMIN, json={"add_caregiver_id": rosa["id"]})
    assert r.status_code == 400


def test_admin_deletes_user(client):
    h, rosa = register(client, "Rosa")
    assert client.delete(f"/api/admin/usuarios/{rosa['id']}", headers=ADMIN).status_code == 200
    assert client.get("/api/yo", headers=h).status_code == 401


def test_admin_page_served(client):
    assert "Panel de administración" in client.get("/admin").text
