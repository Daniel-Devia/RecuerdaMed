from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "sqlite:///./data/recuerdamed.db"
    data_dir: str = "./data"                 # aquí se guardan la base de datos y las claves VAPID
    default_timezone: str = "America/Bogota"
    # Contacto que se envía a los servicios de push (Apple lo exige). Pon un correo real tuyo.
    vapid_subject: str = "mailto:recordatorios@example.com"
    push_enabled: bool = True                # false en los tests
    # Clave del panel /admin. Si se deja vacía, se genera una y se guarda en data/admin.key
    admin_key: str = ""
    # En la nube (Vercel) no hay disco persistente: las claves van en variables de entorno.
    # Genéralas con:  python -m scripts.generar_claves
    vapid_private_key: str = ""   # base64url de la clave privada (32 bytes)
    app_secret: str = ""          # 64 caracteres hex; firma enlaces de confirmación y calendario
    cron_secret: str = ""         # clave con la que Supabase llama a /api/cron/tick
    run_scheduler: bool = True    # False en Vercel: el reloj lo lleva Supabase (pg_cron)

    # Recordatorios (minutos)
    # Ciclo de cada toma:  aviso → margen para tomarla → reconfirmación (se repite) → cuidador
    grace_minutes: int = 10                  # margen tras el aviso para tomar el medicamento
    confirm_repeat_minutes: int = 3          # la reconfirmación se repite cada N minutos
    max_confirmations: int = 3               # reconfirmaciones antes de alertar al cuidador
    snooze_minutes: int = 10
    stale_after_minutes: int = 120           # tomas más viejas (servidor apagado) no se avisan
    schedule_days_ahead: int = 2


@lru_cache
def get_settings() -> Settings:
    return Settings()
