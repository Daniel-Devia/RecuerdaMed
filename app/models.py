from __future__ import annotations

import enum
from datetime import date, datetime, timezone
from typing import Optional

from sqlalchemy import JSON, Date, DateTime, Enum, ForeignKey, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base

# Las fechas se guardan en UTC "naive"; la zona horaria vive en Person.timezone.


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


class DoseStatus(str, enum.Enum):
    pending = "pending"         # aún no es la hora
    notified = "notified"       # 1. aviso enviado; margen para tomarla
    confirming = "confirming"   # 2. reconfirmación: alarma hasta que confirme
    taken = "taken"
    missed = "missed"


class Person(Base):
    """Una cuenta por dispositivo/persona, sin contraseña: se identifica con un token secreto."""

    __tablename__ = "persons"

    id: Mapped[int] = mapped_column(primary_key=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(120))
    timezone: Mapped[str] = mapped_column(String(64), default="America/Bogota")
    consent_at: Mapped[datetime] = mapped_column(DateTime)
    paused: Mapped[bool] = mapped_column(default=False)
    invite_code: Mapped[Optional[str]] = mapped_column(String(32), unique=True)  # obsoleto: ver Invite
    caregiver_id: Mapped[Optional[int]] = mapped_column(ForeignKey("persons.id"))  # obsoleto: ver CareLink
    # Perfil preparado por un familiar: aún no lo ha aceptado en su teléfono (no recibe avisos hasta entonces)
    needs_accept: Mapped[Optional[bool]] = mapped_column(default=False)
    prepared_by_id: Mapped[Optional[int]] = mapped_column(ForeignKey("persons.id"))
    # "Seguro": huella de los medicamentos la última vez que descargó el calendario del teléfono
    calendar_signature: Mapped[Optional[str]] = mapped_column(String(64))
    calendar_synced_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    prepared_by: Mapped[Optional["Person"]] = relationship(remote_side=[id], foreign_keys=[prepared_by_id])
    subscriptions: Mapped[list["PushSubscription"]] = relationship(back_populates="person", cascade="all, delete-orphan")


class CareLink(Base):
    """Un familiar (caregiver) acompaña a un paciente. Un paciente puede tener varios y viceversa."""

    __tablename__ = "care_links"
    __table_args__ = (UniqueConstraint("patient_id", "caregiver_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    patient_id: Mapped[int] = mapped_column(ForeignKey("persons.id"), index=True)
    caregiver_id: Mapped[int] = mapped_column(ForeignKey("persons.id"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    patient: Mapped[Person] = relationship(foreign_keys=[patient_id])
    caregiver: Mapped[Person] = relationship(foreign_keys=[caregiver_id])


class Invite(Base):
    """Enlace para que familiares acompañen a un paciente. Reutilizable hasta que caduca
    (se puede compartir en el grupo de WhatsApp de la familia)."""

    __tablename__ = "invites"

    code: Mapped[str] = mapped_column(String(32), primary_key=True)
    patient_id: Mapped[int] = mapped_column(ForeignKey("persons.id"), index=True)
    created_by_id: Mapped[int] = mapped_column(ForeignKey("persons.id"))
    expires_at: Mapped[datetime] = mapped_column(DateTime)
    uses: Mapped[int] = mapped_column(default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    patient: Mapped[Person] = relationship(foreign_keys=[patient_id])
    created_by: Mapped[Person] = relationship(foreign_keys=[created_by_id])


class PushSubscription(Base):
    __tablename__ = "push_subscriptions"

    id: Mapped[int] = mapped_column(primary_key=True)
    person_id: Mapped[int] = mapped_column(ForeignKey("persons.id"), index=True)
    endpoint: Mapped[str] = mapped_column(Text, unique=True)
    keys: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    person: Mapped[Person] = relationship(back_populates="subscriptions")

    def info(self) -> dict:
        return {"endpoint": self.endpoint, "keys": self.keys}


class Medication(Base):
    __tablename__ = "medications"

    id: Mapped[int] = mapped_column(primary_key=True)
    patient_id: Mapped[int] = mapped_column(ForeignKey("persons.id"), index=True)
    name: Mapped[str] = mapped_column(String(200))           # "Losartán 50 mg"
    notes: Mapped[str] = mapped_column(String(300), default="")  # "con comida"
    times: Mapped[list] = mapped_column(JSON)                # ["08:00", "20:00"] hora local
    start_date: Mapped[date] = mapped_column(Date)
    end_date: Mapped[Optional[date]] = mapped_column(Date)   # inclusive; None = indefinido
    active: Mapped[bool] = mapped_column(default=True)

    patient: Mapped[Person] = relationship()


class Dose(Base):
    __tablename__ = "doses"
    __table_args__ = (UniqueConstraint("medication_id", "scheduled_at"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    medication_id: Mapped[int] = mapped_column(ForeignKey("medications.id"))
    patient_id: Mapped[int] = mapped_column(ForeignKey("persons.id"), index=True)
    scheduled_at: Mapped[datetime] = mapped_column(DateTime, index=True)
    status: Mapped[DoseStatus] = mapped_column(Enum(DoseStatus), default=DoseStatus.pending, index=True)
    snooze_until: Mapped[Optional[datetime]] = mapped_column(DateTime)
    reminders_sent: Mapped[int] = mapped_column(default=0)
    last_reminded_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    caregiver_alerted_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    taken_at: Mapped[Optional[datetime]] = mapped_column(DateTime)

    medication: Mapped[Medication] = relationship()
    patient: Mapped[Person] = relationship()


class AppState(Base):
    """Valores sueltos del sistema, p. ej. la última vez que se revisaron los recordatorios."""

    __tablename__ = "app_state"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[str] = mapped_column(Text, default="")
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
