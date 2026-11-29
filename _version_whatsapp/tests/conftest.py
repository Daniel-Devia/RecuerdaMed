import pytest
from sqlalchemy.orm import sessionmaker

from app import services
from app.db import init_db, make_engine
from app.extraction import ExtractedMedication, PrescriptionExtraction


class FakeMessenger:
    def __init__(self):
        self.sent = []

    def send_text(self, to, text):
        self.sent.append(("text", to, text))

    def send_buttons(self, to, body, buttons):
        self.sent.append(("buttons", to, body, list(buttons)))

    def send_template(self, to, name, params, button_payloads=None):
        self.sent.append(("template", to, name, params, button_payloads))

    def download_media(self, media_id):
        return b"fake-image", "image/jpeg"

    def last(self, to=None):
        msgs = [m for m in self.sent if to is None or m[1] == to]
        return msgs[-1] if msgs else None

    def texts(self, to=None):
        return " | ".join(str(m[2]) for m in self.sent if to is None or m[1] == to)


class FakeCaller:
    def __init__(self):
        self.calls = []

    def call_for_dose(self, phone, dose_id):
        self.calls.append((phone, dose_id))
        return "CA123"


def med(**kw):
    base = dict(name="Amoxicilina", dose="1 cápsula 500 mg", frequency_hours=8, times_per_day=None,
                specific_times=[], duration_days=7, as_needed=False, instructions="", confidence="alta")
    base.update(kw)
    return ExtractedMedication(**base)


class FakeExtractor:
    def __init__(self):
        self.result = PrescriptionExtraction(is_prescription=True, patient_name=None,
                                             medications=[med()], unreadable_parts=[], notes="")
        self.corrections = []

    def extract(self, data, mime):
        return self.result

    def extract_text(self, text):
        return self.result

    def correct(self, previous, correction):
        self.corrections.append(correction)
        return PrescriptionExtraction(**{**previous.model_dump(), "medications": [
            {**previous.medications[0].model_dump(), "duration_days": 10}]})


@pytest.fixture
def db():
    engine = make_engine("sqlite://")
    init_db(engine)
    session = sessionmaker(bind=engine, expire_on_commit=False)()
    yield session
    session.close()


@pytest.fixture
def fakes():
    m, c, e = FakeMessenger(), FakeCaller(), FakeExtractor()
    services.override(messenger=m, caller=c, extractor=e)
    return m, c, e
