"""Prueba la lectura de recetas contra la API real de Claude.

Uso:
  .venv/bin/python -m scripts.probar_receta muestras/receta.jpg
  .venv/bin/python -m scripts.probar_receta --texto "Amoxicilina 500 mg cada 8 horas por 7 días"
"""
import argparse
import mimetypes
import sys
import time
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

from app.extraction import ClaudeExtractor, ExtractionError  # noqa: E402
from app.texts import extraction_summary  # noqa: E402


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("archivo", nargs="?")
    p.add_argument("--texto")
    args = p.parse_args()
    ex = ClaudeExtractor()
    t0 = time.time()
    try:
        if args.texto:
            result = ex.extract_text(args.texto)
        elif args.archivo:
            path = Path(args.archivo)
            mime = mimetypes.guess_type(path.name)[0] or "image/jpeg"
            result = ex.extract(path.read_bytes(), mime)
        else:
            p.error("indica un archivo o --texto")
    except ExtractionError as e:
        print(f"❌ Error de extracción: {e} ({e.__cause__!r})")
        return 1
    print(f"⏱️  {time.time() - t0:.1f} s\n")
    print(result.model_dump_json(indent=2))
    print("\n--- Mensaje que vería el usuario ---\n")
    print(extraction_summary(result, "ti"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
