import os
import tempfile

_tmp = tempfile.mkdtemp(prefix="recuerdamed-test-")
os.environ["DATABASE_URL"] = f"sqlite:///{_tmp}/test.db"
os.environ["DATA_DIR"] = _tmp
os.environ["ADMIN_KEY"] = "clave-de-prueba"

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app import push  # noqa: E402
from app.db import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402


class FakeSender:
    def __init__(self):
        self.sent = []          # (endpoint, payload)
        self.gone = set()       # endpoints que responden 410

    def send(self, subscription, payload):
        if subscription["endpoint"] in self.gone:
            return False
        self.sent.append((subscription["endpoint"], payload))
        return True

    def to(self, endpoint):
        return [p for e, p in self.sent if e == endpoint]


@pytest.fixture(autouse=True)
def clean_db():
    from app import models  # noqa: F401
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    yield


@pytest.fixture
def sender():
    s = FakeSender()
    push.set_sender(s)
    return s


@pytest.fixture
def client():
    return TestClient(app)  # sin "with": no arranca el planificador


@pytest.fixture
def db():
    s = SessionLocal()
    yield s
    s.close()


def register(client, name, endpoint=None, invite=None):
    r = client.post("/api/registro", json={"name": name, "consent": True, "timezone": "America/Bogota", "invite": invite})
    assert r.status_code == 200, r.text
    token = r.json()["token"]
    h = {"Authorization": f"Bearer {token}"}
    if endpoint:
        assert client.post("/api/push/suscribir", headers=h,
                           json={"endpoint": endpoint, "keys": {"p256dh": "x", "auth": "y"}}).status_code == 200
    return h, r.json()["me"]
