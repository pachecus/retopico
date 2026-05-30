"""
cleanMessage.py
---------------
Lee los mensajes de la tabla `messages` que aún no tienen clean_message_m,
los pasa por StopWordsFilter y escribe el resultado de vuelta en la DB.

Uso:
    python cleanMessage.py            # procesa todos los mensajes sin limpiar
    python cleanMessage.py --all      # re-procesa TODOS (sobreescribe)
    python cleanMessage.py --dry-run  # muestra qué haría sin tocar la DB
"""

import os
import sys
import argparse
from sqlalchemy import create_engine, text
from sqlalchemy.exc import SQLAlchemyError
from dotenv import load_dotenv

# ── Asegurar que stop_words.py y sus dependencias sean importables ──────────
# cleanMessage.py está una carpeta adentro; subimos un nivel para encontrar stop_words.py
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from stop_words import StopWordsFilter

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
    Si reprocess_all=False solo trae los que tienen clean_message_m NULL o vacío.
    """
    if reprocess_all:
        sql = "SELECT id_m, message_m FROM messages ORDER BY id_m"
    else:
        sql = """
            SELECT id_m, message_m
            FROM messages
            WHERE clean_message_m IS NULL OR clean_message_m = ''
            ORDER BY id_m
        """
    result = conn.execute(text(sql))
    return result.fetchall()


def update_batch(conn, batch: list[dict]):
    """Actualiza clean_message_m para un lote de mensajes."""
    conn.execute(
        text("UPDATE messages SET clean_message_m = :clean WHERE id_m = :id_m"),
        batch,
    )


# ============================================================
# MAIN
# ============================================================

def main():
    parser = argparse.ArgumentParser(description="Limpia mensajes de la DB.")
    parser.add_argument(
        "--force",
        action="store_true",
        help="Re-procesa TODOS los mensajes, incluso los que ya tienen clean_message_m (sobreescribe)"
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Muestra qué haría sin escribir nada en la DB"
    )
    args = parser.parse_args()

    engine  = build_engine()
    filtro  = StopWordsFilter()

    with engine.connect() as conn:
        print("🔍  Consultando mensajes…")
        rows = fetch_messages(conn, reprocess_all=args.force)

        if not rows:
            print("✅  No hay mensajes pendientes de limpiar.")
            return

        total   = len(rows)
        modo    = "todos (--force)" if args.force else "solo NULL/vacíos"
        print(f"📨  Mensajes a procesar: {total}  [{modo}]")
        if args.dry_run:
            print("⚠️   Modo dry-run: no se escribirá nada en la DB.\n")

        batch   = []
        errores = 0

        for i, (id_m, message_m) in enumerate(rows, start=1):
            try:
                tokens = filtro.filter(message_m or "")
                clean  = " ".join(tokens)
            except Exception as e:
                print(f"  ⚠️  id_m={id_m}: error al filtrar → {e}")
                clean  = ""
                errores += 1

            if args.dry_run:
                # Mostrar muestra cada 100 mensajes para no saturar la consola
                if i <= 5 or i % 100 == 0:
                    preview_orig  = (message_m or "")[:80]
                    preview_clean = clean[:80]
                    print(f"  [{i}/{total}] id={id_m}")
                    print(f"    IN : {preview_orig}")
                    print(f"    OUT: {preview_clean}\n")
                continue

            batch.append({"id_m": id_m, "clean": clean})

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

    if args.dry_run:
        print("✅  Dry-run completado. Ningún registro fue modificado.")
    else:
        print(f"\n✅  Listo. {total - errores}/{total} mensajes limpiados."
              + (f" ({errores} errores)" if errores else ""))


if __name__ == "__main__":
    main()