import logging
import os
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import DeclarativeBase, sessionmaker
from sqlalchemy.pool import NullPool

from app.config import get_settings

log = logging.getLogger(__name__)


class Base(DeclarativeBase):
    pass


def normalize_url(url: str) -> str:
    """Supabase entrega 'postgresql://...' o 'postgres://...'; SQLAlchemy necesita el driver explícito."""
    for prefix in ("postgres://", "postgresql://"):
        if url.startswith(prefix):
            return "postgresql+psycopg://" + url[len(prefix):]
    return url


def is_serverless() -> bool:
    return bool(os.environ.get("VERCEL"))


def make_engine(url: str):
    url = normalize_url(url)
    if url.startswith("sqlite:///./"):
        Path(url.removeprefix("sqlite:///")).parent.mkdir(parents=True, exist_ok=True)
    if url.startswith("sqlite"):
        return create_engine(url, connect_args={"check_same_thread": False})
    # Postgres (Supabase). En funciones serverless no se reutilizan conexiones: NullPool + pooler de Supabase.
    kwargs = {"pool_pre_ping": True}
    if is_serverless():
        kwargs = {"poolclass": NullPool, "connect_args": {"prepare_threshold": None}}
    return create_engine(url, **kwargs)


engine = make_engine(get_settings().database_url)
SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)


def init_db(bind=None) -> None:
    from app import models  # noqa: F401

    bind = bind or engine
    Base.metadata.create_all(bind)
    _add_missing_columns(bind)
    _migrate_caregivers(bind)
    if bind.dialect.name == "postgresql":
        _lock_public_api(bind)
    elif bind.dialect.name == "sqlite":
        _protect_files()


def _add_missing_columns(bind) -> None:
    """Migración mínima: añade columnas nuevas a tablas que ya existían (sin borrar datos)."""
    insp = inspect(bind)
    with bind.begin() as conn:
        for table in Base.metadata.sorted_tables:
            if not insp.has_table(table.name):
                continue
            existing = {c["name"] for c in insp.get_columns(table.name)}
            for col in table.columns:
                if col.name not in existing:
                    col_type = col.type.compile(dialect=bind.dialect)
                    conn.execute(text(f'ALTER TABLE "{table.name}" ADD COLUMN "{col.name}" {col_type}'))
                    log.info("Columna añadida: %s.%s", table.name, col.name)


def _migrate_caregivers(bind) -> None:
    """Antes había un único cuidador por paciente (persons.caregiver_id). Lo pasamos a care_links."""
    with bind.begin() as conn:
        rows = conn.execute(text("SELECT id, caregiver_id FROM persons WHERE caregiver_id IS NOT NULL")).all()
        for patient_id, caregiver_id in rows:
            exists = conn.execute(text("SELECT 1 FROM care_links WHERE patient_id = :p AND caregiver_id = :c"),
                                  {"p": patient_id, "c": caregiver_id}).first()
            if not exists:
                conn.execute(text("INSERT INTO care_links (patient_id, caregiver_id, created_at) VALUES (:p, :c, :t)"),
                             {"p": patient_id, "c": caregiver_id, "t": datetime.now(timezone.utc).replace(tzinfo=None).isoformat(sep=" ")})
            conn.execute(text("UPDATE persons SET caregiver_id = NULL WHERE id = :p"), {"p": patient_id})
        if rows:
            log.info("Migrados %s vínculos de cuidador a care_links", len(rows))


def _lock_public_api(bind) -> None:
    """Supabase publica automáticamente las tablas del esquema public en su API REST.
    Activamos RLS sin políticas: nadie puede leerlas desde fuera; la app entra como dueña de la base."""
    with bind.begin() as conn:
        public_roles = [r for r in ("anon", "authenticated")
                        if conn.execute(text("select 1 from pg_roles where rolname = :r"), {"r": r}).first()]
        for table in Base.metadata.sorted_tables:
            conn.execute(text(f'ALTER TABLE "{table.name}" ENABLE ROW LEVEL SECURITY'))
            # Segunda barrera: los roles de la API pública no tienen ningún permiso sobre estas tablas.
            for role in public_roles:
                conn.execute(text(f'REVOKE ALL ON TABLE "{table.name}" FROM {role}'))


def _protect_files() -> None:
    """Solo el usuario que ejecuta el servidor puede leer la base de datos y las claves."""
    data = Path(get_settings().data_dir)
    if data.exists():
        data.chmod(0o700)
        for f in data.iterdir():
            if f.is_file():
                f.chmod(0o600)
