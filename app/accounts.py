"""Utilidades de cuentas compartidas por la app y el panel de administración."""
from __future__ import annotations

import hashlib
import secrets
from typing import List, Tuple

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.models import CareLink, Dose, Invite, Medication, Person


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def new_token() -> Tuple[str, str]:
    """(token para el usuario, hash que se guarda). El token en claro nunca se guarda."""
    token = secrets.token_urlsafe(32)
    return token, hash_token(token)


def access_url(base_url: str, token: str) -> str:
    return f"{base_url.rstrip('/')}/?acceso={token}"


def caregivers_of(db: Session, patient: Person) -> List[Person]:
    return list(db.scalars(select(Person).join(CareLink, CareLink.caregiver_id == Person.id)
                           .where(CareLink.patient_id == patient.id).order_by(Person.name)))


def patients_of(db: Session, caregiver: Person) -> List[Person]:
    return list(db.scalars(select(Person).join(CareLink, CareLink.patient_id == Person.id)
                           .where(CareLink.caregiver_id == caregiver.id).order_by(Person.name)))


def is_caregiver(db: Session, caregiver: Person, patient: Person) -> bool:
    return db.scalar(select(CareLink.id).where(CareLink.patient_id == patient.id,
                                               CareLink.caregiver_id == caregiver.id)) is not None


def link(db: Session, patient: Person, caregiver: Person) -> None:
    if patient.id != caregiver.id and not is_caregiver(db, caregiver, patient):
        db.add(CareLink(patient_id=patient.id, caregiver_id=caregiver.id))
        db.flush()


def unlink(db: Session, patient: Person, caregiver: Person) -> None:
    db.execute(delete(CareLink).where(CareLink.patient_id == patient.id, CareLink.caregiver_id == caregiver.id))


def delete_person(db: Session, person: Person) -> None:
    """Borra todos los datos de la persona (derecho de supresión)."""
    for dose in db.scalars(select(Dose).where(Dose.patient_id == person.id)):
        db.delete(dose)
    for med in db.scalars(select(Medication).where(Medication.patient_id == person.id)):
        db.delete(med)
    db.execute(delete(CareLink).where((CareLink.patient_id == person.id) | (CareLink.caregiver_id == person.id)))
    db.execute(delete(Invite).where((Invite.patient_id == person.id) | (Invite.created_by_id == person.id)))
    for p in db.scalars(select(Person).where((Person.caregiver_id == person.id) | (Person.prepared_by_id == person.id))):
        if p.caregiver_id == person.id:
            p.caregiver_id = None
        if p.prepared_by_id == person.id:
            p.prepared_by_id = None
    db.flush()
    db.delete(person)
