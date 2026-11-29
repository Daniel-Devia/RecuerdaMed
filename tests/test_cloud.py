"""Piezas para el despliegue en Vercel + Supabase."""
from datetime import timedelta

from sqlalchemy import create_mock_engine, select

from app import reminders
from app.calendar_ics import calendar_status, meds_signature
from app.config import get_settings
from app.db import Base, normalize_url
from app.models import Medication, utcnow
from tests.conftest import register


def test_normalize_supabase_url():
    assert normalize_url("postgresql://u:p@h:6543/postgres").startswith("postgresql+psycopg://")
    assert normalize_url("postgres://u:p@h/db").startswith("postgresql+psycopg://")
    assert normalize_url("sqlite:///./x.db") == "sqlite:///./x.db"


def test_schema_compiles_for_postgres():
    ddl = []
    engine = create_mock_engine("postgresql+psycopg://", lambda sql, *a, **k: ddl.append(str(sql.compile(dialect=engine.dialect))))
    Base.metadata.create_all(engine, checkfirst=False)
    sql = "\n".join(ddl)
    assert "CREATE TABLE persons" in sql and "CREATE TABLE app_state" in sql


def test_cron_requires_secret(client, monkeypatch):
    monkeypatch.setattr(get_settings(), "cron_secret", "s3creto")
    assert client.post("/api/cron/tick").status_code == 401
    assert client.post("/api/cron/tick", headers={"X-Cron-Secret": "malo"}).status_code == 401
    r = client.post("/api/cron/tick", headers={"X-Cron-Secret": "s3creto"})
    assert r.status_code == 200 and "notices" in r.json()
    # Vercel Cron manda "Authorization: Bearer ..."
    assert client.get("/api/cron/tick", headers={"Authorization": "Bearer s3creto"}).status_code == 200


def test_cron_disabled_without_secret(client, monkeypatch):
    monkeypatch.setattr(get_settings(), "cron_secret", "")
    assert client.post("/api/cron/tick", headers={"X-Cron-Secret": ""}).status_code == 401


def test_health_reports_heartbeat(db, client):
    assert client.get("/api/salud").json()["ok"] is False  # nunca ha corrido
    reminders.tick(db)
    assert client.get("/api/salud").json()["ok"] is True
    reminders.heartbeat(db, utcnow() - timedelta(minutes=10))
    db.commit()
    assert client.get("/api/salud").json()["ok"] is False


def test_calendar_safety_net_status(db, client):
    h, me = register(client, "Rosa")
    st = lambda: client.get("/api/calendario/estado", headers=h).json()["status"]  # noqa: E731
    assert st() == "empty"
    client.post("/api/medicamentos", headers=h, json={"name": "Losartán", "times": ["08:00"]})
    assert st() == "none"
    url = client.post("/api/calendario", headers=h).json()["url"]
    client.get(url.split("testserver", 1)[1])
    assert st() == "ok"
    client.post("/api/medicamentos", headers=h, json={"name": "Metformina", "times": ["20:00"]})
    assert st() == "stale"
    users = client.get("/api/admin/usuarios", headers={"X-Admin-Key": "clave-de-prueba"}).json()
    assert users[0]["calendar"] == "stale"


def test_signature_changes_with_times():
    a = Medication(id=1, name="X", times=["08:00"], end_date=None)
    b = Medication(id=1, name="X", times=["09:00"], end_date=None)
    assert meds_signature([a]) != meds_signature([b])
    assert calendar_status(meds_signature([a]), [a]) == "ok"


def test_vapid_from_env(monkeypatch):
    import base64

    from cryptography.hazmat.primitives.asymmetric import ec

    from app import push
    raw = ec.generate_private_key(ec.SECP256R1()).private_numbers().private_value.to_bytes(32, "big")
    monkeypatch.setattr(get_settings(), "vapid_private_key", base64.urlsafe_b64encode(raw).rstrip(b"=").decode())
    push.vapid.cache_clear()
    try:
        _, public = push.vapid()
        assert len(public) > 80
    finally:
        monkeypatch.undo()
        push.vapid.cache_clear()
