from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # General
    database_url: str = "sqlite:///./recuerdamed.db"
    public_base_url: str = "http://localhost:8000"  # URL pública (ngrok en desarrollo) para Twilio
    default_timezone: str = "America/Bogota"
    # dry_run=True: no se envía nada a Meta ni a Twilio, solo se registra en el log.
    dry_run: bool = True
    validate_signatures: bool = True

    # Claude (lectura de recetas)
    anthropic_model: str = "claude-opus-5-5"

    # WhatsApp Cloud API (Meta)
    whatsapp_token: str = ""
    whatsapp_phone_number_id: str = ""
    whatsapp_verify_token: str = "cambia-este-token"
    whatsapp_app_secret: str = ""
    whatsapp_api_version: str = "v23.0"
    whatsapp_template_lang: str = "es"
    reminder_template: str = "recordatorio_medicamento"
    caregiver_template: str = "alerta_cuidador"

    # Twilio Voice
    twilio_account_sid: str = ""
    twilio_auth_token: str = ""
    twilio_from_number: str = ""  # +1..., +57...
    twilio_voice: str = "Polly.Mia-Neural"
    twilio_language: str = "es-MX"

    # Escalada (minutos)
    call_after_minutes: int = 15        # sin confirmar por WhatsApp -> llamada
    caregiver_after_minutes: int = 15   # sin confirmar tras la llamada -> aviso al cuidador
    snooze_minutes: int = 10
    stale_after_minutes: int = 120      # tomas más viejas que esto (p. ej. servidor caído) no se avisan
    schedule_days_ahead: int = 2


@lru_cache
def get_settings() -> Settings:
    return Settings()
