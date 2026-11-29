from __future__ import annotations

import enum
from datetime import date, datetime, timezone
from typing import Optional

from sqlalchemy import JSON, Date, DateTime, Enum, ForeignKey, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)

# Todas las fechas/horas se guardan en UTC "naive"; la zona horaria vive en Person.timezone.


class ConvState(str, enum.Enum):
    idle = "idle"
    awaiting_consent = "awaiting_consent"
    awaiting_patient_choice = "awaiting_patient_choice"   # cuidador: ¿para quién es la receta?
    awaiting_confirmation = "awaiting_confirmation"       # revisar lo extraído
    awaiting_correction = "awaiting_correction"           # escribir qué corregir


class PrescriptionStatus(str, enum.Enum):
    pending = "pending"
    active = "active"
    rejected = "rejected"


class DoseStatus(str, enum.Enum):
    pending = "pending"      # aún no es la hora
    notified = "notified"    # WhatsApp enviado
    called = "called"        # llamada realizada
    taken = "taken"
    missed = "missed"


class Person(Base):
    __tablename__ = "persons"

    id: Mapped[int] = mapped_column(primary_key=True)
    phone: Mapped[str] = mapped_column(String(20), unique=True, index=True)  # E.164 sin "+", como lo envía WhatsApp
    name: Mapped[Optional[str]] = mapped_column(String(120))
    timezone: Mapped[str] = mapped_column(String(64), default="America/Bogota")
    consent_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    opted_out: Mapped[bool] = mapped_column(default=False)
    last_inbound_at: Mapped[Optional[datetime]] = mapped_column(DateTime)  # ventana de 24 h de WhatsApp

    caregiver_id: Mapped[Optional[int]] = mapped_column(ForeignKey("persons.id"))
    caregiver: Mapped[Optional["Person"]] = relationship(remote_side=[id], foreign_keys=[caregiver_id])

    state: Mapped[ConvState] = mapped_column(Enum(ConvState), default=ConvState.idle)
    pending_media_id: Mapped[Optional[str]] = mapped_column(String(128))
    pending_media_mime: Mapped[Optional[str]] = mapped_column(String(64))
    pending_prescription_id: Mapped[Optional[int]] = mapped_column(ForeignKey("prescriptions.id", use_alter=True))

    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    @property
    def display_name(self) -> str:
        return self.name or f"+{self.phone}"


class Prescription(Base):
    __tablename__ = "prescriptions"

    id: Mapped[int] = mapped_column(primary_key=True)
    patient_id: Mapped[int] = mapped_column(ForeignKey("persons.id"))
    uploaded_by_id: Mapped[int] = mapped_column(ForeignKey("persons.id"))
    status: Mapped[PrescriptionStatus] = mapped_column(Enum(PrescriptionStatus), default=PrescriptionStatus.pending)
    # La foto NO se guarda: se descarga, se procesa en memoria y se descarta. Solo queda lo extraído.
    extracted: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    patient: Mapped[Person] = relationship(foreign_keys=[patient_id])
    uploaded_by: Mapped[Person] = relationship(foreign_keys=[uploaded_by_id])


class Medication(Base):
    __tablename__ = "medications"

    id: Mapped[int] = mapped_column(primary_key=True)
    prescription_id: Mapped[int] = mapped_column(ForeignKey("prescriptions.id"))
    patient_id: Mapped[int] = mapped_column(ForeignKey("persons.id"), index=True)
    name: Mapped[str] = mapped_column(String(200))
    dose: Mapped[str] = mapped_column(String(200))
    instructions: Mapped[str] = mapped_column(Text, default="")
    times: Mapped[list] = mapped_column(JSON, default=list)  # ["08:00", "20:00"] en hora local del paciente
    start_date: Mapped[date] = mapped_column(Date)
    end_date: Mapped[Optional[date]] = mapped_column(Date)  # inclusive; None = indefinido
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
    notified_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    called_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    caregiver_alerted_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    taken_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    confirmed_via: Mapped[Optional[str]] = mapped_column(String(20))  # whatsapp | llamada

    medication: Mapped[Medication] = relationship()
    patient: Mapped[Person] = relationship()


class ProcessedMessage(Base):
    """Meta reintenta webhooks: guardamos los IDs para no procesar dos veces."""

    __tablename__ = "processed_messages"

    id: Mapped[str] = mapped_column(String(128), primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
