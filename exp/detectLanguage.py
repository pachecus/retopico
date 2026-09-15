"""
detectLanguage.py
------------------
Lee los mensajes de la tabla `messages` que todavía no tienen idioma
detectado (`language_m IS NULL`), les corre detección de idioma encima y
escribe el resultado en las columnas `language_m` y
`language_probability_m` de esa misma fila.

Motor de detección: `py3langid` (único). Al final se imprime un resumen
de cuántos mensajes obtuvieron idioma y cuántos quedaron sin resultado
(texto vacío o error interno del clasificador).

A diferencia de cleanMessage.py, acá no hay una tabla intermedia tipo
`messages_clean` ni una versión (`id_sw`) que administrar: el resultado
de la detección se guarda directamente en `messages`, una vez por
mensaje (no hay múltiples "versiones" de idioma como sí las había de
stopwords).

Uso:
    python detectLanguage.py                 # procesa pendientes (language_m IS NULL)
    python detectLanguage.py --force         # re-procesa TODOS los mensajes (sobreescribe)
    python detectLanguage.py --dry-run       # muestra qué haría sin tocar la DB
"""

import os
import sys
import argparse
from collections import Counter

from sqlalchemy import create_engine, text
from sqlalchemy.exc import SQLAlchemyError
from dotenv import load_dotenv

from py3langid.langid import LanguageIdentifier, MODEL_FILE

load_dotenv()

# ============================================================
# CONFIGURACIÓN
# ============================================================
DB_USER     = os.getenv("DB_USER")
DB_PASSWORD = os.getenv("DB_PASSWORD")
DB_HOST     = os.getenv("DB_HOST")
DB_PORT     = os.getenv("DB_PORT")
DB_NAME     = "social_media_db"

DATABASE_URL = f"mysql+pymysql://{DB_USER}:{DB_PASSWORD}@{DB_HOST}:{DB_PORT}/{DB_NAME}"

BATCH_SIZE = 500   # mensajes por commit

# norm_probs=True para que classify() devuelva probabilidad normalizada
# (0.0-1.0) en vez del score log-likelihood crudo.
_PY3LANGID = LanguageIdentifier.from_model_file(MODEL_FILE, norm_probs=True)

# Opcional: restringir el set de idiomas candidatos a los relevantes para
# nuestros datos mejora precisión y velocidad (ver README). Ejemplo:
# _PY3LANGID.set_languages(["es", "ca", "gl", "pt", "en"])


# ============================================================
# HELPERS
# ============================================================

def build_engine():
    try:
        engine = create_engine(DATABASE_URL)
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        return engine
    except Exception as e:
        print(f"❌  Error de conexión: {e}")
        sys.exit(1)


def fetch_messages(conn, reprocess_all: bool) -> list[tuple]:
    """
    Devuelve lista de (id_m, message_m).

    - reprocess_all=False: solo los mensajes con language_m IS NULL.
    - reprocess_all=True: TODOS los mensajes (se van a sobreescribir).
    """
    if reprocess_all:
        sql = "SELECT id_m, message_m FROM messages ORDER BY id_m"
    else:
        sql = "SELECT id_m, message_m FROM messages WHERE language_m IS NULL ORDER BY id_m"
    result = conn.execute(text(sql))
    return result.fetchall()


def detect_language(message_m: str):
    """
    Detecta idioma y probabilidad de un texto usando py3langid.

    Devuelve (language, probability). Si el texto está vacío o el
    clasificador falla, devuelve (None, None) — mejor un NULL explícito
    en la DB que un idioma inventado.
    """
    if not message_m or not message_m.strip():
        return None, None

    try:
        language, probability = _PY3LANGID.classify(message_m)
        return language, float(probability)
    except Exception:
        return None, None


def update_batch(conn, batch: list[dict]):
    """Actualiza language_m y language_probability_m para un lote de mensajes."""
    conn.execute(
        text("""
            UPDATE messages
            SET language_m = :language,
                language_probability_m = :probability
            WHERE id_m = :id_m
        """),
        batch,
    )


# ============================================================
# MAIN
# ============================================================

def main():
    parser = argparse.ArgumentParser(description="Detecta el idioma de los mensajes de la DB.")
    parser.add_argument(
        "--force",
        action="store_true",
        help="Re-procesa TODOS los mensajes, incluso los que ya tienen idioma (sobreescribe)"
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Muestra qué haría sin escribir nada en la DB"
    )
    args = parser.parse_args()

    engine = build_engine()

    with engine.connect() as conn:
        print("🔍  Consultando mensajes…")
        rows = fetch_messages(conn, reprocess_all=args.force)

        if not rows:
            print("✅  No hay mensajes pendientes de detectar idioma.")
            return

        total = len(rows)
        modo  = "todos (--force)" if args.force else "solo pendientes"
        print(f"📨  Mensajes a procesar: {total}  [{modo}]")
        if args.dry_run:
            print("⚠️   Modo dry-run: no se escribirá nada en la DB.\n")

        batch          = []
        errores        = 0
        result_counts  = Counter()  # True (con idioma) / False (sin idioma)

        for i, (id_m, message_m) in enumerate(rows, start=1):
            try:
                language, probability = detect_language(message_m)
            except Exception as e:
                print(f"  ⚠️  id_m={id_m}: error al detectar idioma → {e}")
                language, probability = None, None
                errores += 1

            result_counts[language is not None] += 1

            if args.dry_run:
                # Mostrar muestra cada 100 mensajes para no saturar la consola
                if i <= 5 or i % 100 == 0:
                    preview = (message_m or "")[:80]
                    print(f"  [{i}/{total}] id={id_m}")
                    print(f"    IN : {preview}")
                    print(f"    OUT: language={language} probability={probability}\n")
                continue

            batch.append({"id_m": id_m, "language": language, "probability": probability})

            # Commit cada BATCH_SIZE filas
            if len(batch) >= BATCH_SIZE:
                try:
                    update_batch(conn, batch)
                    conn.commit()
                    print(f"  ✔  {i}/{total} mensajes procesados…")
                except SQLAlchemyError as e:
                    print(f"  ❌  Error al guardar lote (hasta id_m={id_m}): {e}")
                    conn.rollback()
                batch = []

        # Commit del último lote parcial
        if batch and not args.dry_run:
            try:
                update_batch(conn, batch)
                conn.commit()
            except SQLAlchemyError as e:
                print(f"  ❌  Error al guardar último lote: {e}")
                conn.rollback()

    print("\n📊  Resultado de la detección:")
    print(f"    con idioma detectado : {result_counts.get(True, 0)}")
    print(f"    sin resultado        : {result_counts.get(False, 0)}")

    if args.dry_run:
        print("\n✅  Dry-run completado. Ningún registro fue modificado.")
    else:
        print(f"\n✅  Listo. {total - errores}/{total} mensajes procesados."
              + (f" ({errores} errores)" if errores else ""))


if __name__ == "__main__":
    main()