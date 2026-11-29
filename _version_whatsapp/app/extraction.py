"""Lectura de recetas médicas con Claude (visión + salida estructurada)."""
from __future__ import annotations

import base64
import json
import logging
from typing import List, Literal, Optional

import anthropic
from pydantic import BaseModel, ConfigDict, ValidationError

from app.config import get_settings

log = logging.getLogger(__name__)


class ExtractedMedication(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    dose: str
    frequency_hours: Optional[int]
    times_per_day: Optional[int]
    specific_times: List[str]
    duration_days: Optional[int]
    as_needed: bool
    instructions: str
    confidence: Literal["alta", "media", "baja"]


class PrescriptionExtraction(BaseModel):
    model_config = ConfigDict(extra="forbid")

    is_prescription: bool
    patient_name: Optional[str]
    medications: List[ExtractedMedication]
    unreadable_parts: List[str]
    notes: str


SYSTEM_PROMPT = """\
Eres el asistente de RecuerdaMed, un servicio que recuerda a pacientes en Colombia y Latinoamérica \
cuándo tomar sus medicamentos. Recibes la foto de una fórmula médica, una caja de medicamento o unas \
indicaciones escritas, y devuelves los medicamentos con su posología.

Reglas:
- Transcribe solo lo que está escrito. Nunca inventes ni completes dosis, frecuencias o duraciones que no \
aparezcan; si algo no se lee, déjalo en null y descríbelo en unreadable_parts.
- Interpreta abreviaturas médicas habituales (c/8h, VO, tab, cáps, x 7 días, PRN, "en ayunas") y escribe \
instructions en español claro para el paciente (p. ej. "Tomar con comida").
- frequency_hours: intervalo en horas si la receta dice "cada N horas". times_per_day: si dice "N veces al día". \
specific_times: horas explícitas en formato HH:MM de 24 h (p. ej. "con el desayuno" no es una hora explícita: \
déjalo vacío y ponlo en instructions).
- duration_days: duración total del tratamiento en días si aparece; null si es indefinido o no se indica.
- as_needed: true si es "si hay dolor", "PRN", "en caso de fiebre", etc. (no se programan recordatorios).
- confidence: "baja" si tuviste que adivinar algo de ese medicamento por mala letra o mala foto.
- Si la imagen no es una receta ni indicaciones de medicamentos, is_prescription=false y medications vacío.
- notes: advertencias breves útiles para el paciente (máx. 2 frases), o cadena vacía. No des consejo médico."""


class ExtractionError(Exception):
    pass


def _schema() -> dict:
    return PrescriptionExtraction.model_json_schema()


class ClaudeExtractor:
    def __init__(self, client: Optional[anthropic.Anthropic] = None):
        self.client = client or anthropic.Anthropic()
        self.model = get_settings().anthropic_model

    def _call(self, content: list) -> PrescriptionExtraction:
        try:
            response = self.client.beta.messages.create(
                model=self.model,
                max_tokens=16000,
                system=SYSTEM_PROMPT,
                # Si un clasificador de seguridad rechaza la petición, la API la reintenta en otro modelo.
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",
                output_config={
                    "effort": "medium",
                    "format": {"type": "json_schema", "schema": _schema()},
                },
                messages=[{"role": "user", "content": content}],
            )
        except anthropic.RateLimitError as e:
            raise ExtractionError("rate_limit") from e
        except anthropic.APIStatusError as e:
            log.exception("Claude API status error %s", e.status_code)
            raise ExtractionError("api_error") from e
        except anthropic.APIConnectionError as e:
            raise ExtractionError("connection") from e

        if response.stop_reason == "refusal":
            raise ExtractionError("refusal")
        if response.stop_reason == "max_tokens":
            raise ExtractionError("truncated")
        text = "".join(b.text for b in response.content if b.type == "text")
        try:
            return PrescriptionExtraction.model_validate(json.loads(text))
        except (json.JSONDecodeError, ValidationError) as e:
            raise ExtractionError("invalid_output") from e

    def extract(self, image: bytes, mime_type: str) -> PrescriptionExtraction:
        data = base64.standard_b64encode(image).decode("ascii")
        if mime_type == "application/pdf":
            block = {"type": "document", "source": {"type": "base64", "media_type": mime_type, "data": data}}
        else:
            block = {"type": "image", "source": {"type": "base64", "media_type": mime_type, "data": data}}
        return self._call([block, {"type": "text", "text": "Extrae los medicamentos de esta receta."}])

    def extract_text(self, indications: str) -> PrescriptionExtraction:
        text = f"Extrae los medicamentos de estas indicaciones escritas:\n<indicaciones>{indications}</indicaciones>"
        return self._call([{"type": "text", "text": text}])

    def correct(self,previous: PrescriptionExtraction, correction: str) -> PrescriptionExtraction:
        text = (
            "Esta es la extracción actual de una receta:\n"
            f"{previous.model_dump_json(indent=2)}\n\n"
            "El paciente o su cuidador pide esta corrección (aplícala y devuelve la extracción completa):\n"
            f"<correccion>{correction}</correccion>"
        )
        return self._call([{"type": "text", "text": text}])
