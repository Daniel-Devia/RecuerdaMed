"""Genera las claves secretas para producción (Vercel) y las guarda en .env.produccion.

Uso:  .venv/bin/python -m scripts.generar_claves

No las imprime en pantalla. Copia cada línea de .env.produccion en
Vercel → tu proyecto → Settings → Environment Variables.
"""
import base64
import os
import secrets
import sys
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric import ec

OUT = Path(".env.produccion")


def main() -> int:
    if OUT.exists() and "--forzar" not in sys.argv:
        print(f"{OUT} ya existe. No lo sobrescribo (cambiar las claves invalida los avisos y enlaces ya creados).")
        print("Si de verdad quieres generarlas de nuevo: python -m scripts.generar_claves --forzar")
        return 1
    private = ec.generate_private_key(ec.SECP256R1())
    raw = private.private_numbers().private_value.to_bytes(32, "big")
    values = {
        "DATABASE_URL": "PEGA_AQUI_LA_CADENA_DE_CONEXION_DE_SUPABASE (Transaction pooler, puerto 6543)",
        "VAPID_PRIVATE_KEY": base64.urlsafe_b64encode(raw).rstrip(b"=").decode(),
        "VAPID_SUBJECT": "mailto:tu-correo@ejemplo.com",
        "APP_SECRET": secrets.token_hex(32),
        "ADMIN_KEY": secrets.token_urlsafe(24),
        "CRON_SECRET": secrets.token_urlsafe(32),
        "RUN_SCHEDULER": "false",
        "DEFAULT_TIMEZONE": "America/Bogota",
    }
    OUT.write_text("".join(f"{k}={v}\n" for k, v in values.items()))
    os.chmod(OUT, 0o600)
    print(f"Claves guardadas en {OUT.resolve()} (solo tu usuario puede leerlo).")
    print("Edita DATABASE_URL y VAPID_SUBJECT, y copia cada línea en las variables de entorno de Vercel.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
