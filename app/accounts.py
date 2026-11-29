"""Utilidades de cuentas compartidas por la app y el panel de administración."""
from __future__ import annotations

import hashlib
import secrets
from typing import Tuple

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Dose, Medication, Person


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def new_token() -> Tuple[str, str]:
    """(token para el usuario, hash que se guarda). El token en claro nunca se guarda."""
    token = secrets.token_urlsafe(32)
    return token, hash_token(token)


def access_url(base_url: str, token: str) -> str:
    return f"{base_url.rstrip('/')}/?acceso={token}"


def delete_person(db: Session, person: Person) -> None:
    """Borra todos los datos de la persona (derecho de supresión)."""
    for dose in db.scalars(select(Dose).where(Dose.patient_id == person.id)):
        db.delete(dose)
    for med in db.scalars(select(Medication).where(Medication.patient_id == person.id)):
        db.delete(med)
    for p in db.scalars(select(Person).where(Person.caregiver_id == person.id)):
        p.caregiver_id = None
    db.delete(person)
