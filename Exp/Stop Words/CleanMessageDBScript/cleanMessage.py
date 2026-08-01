"""
cleanMessage.py
---------------
Lee los mensajes de la tabla `messages` que aún no tienen una fila
correspondiente en `messages_clean` para el `id_sw` indicado, los pasa
por StopWordsFilter y escribe el resultado en `messages_clean`
(clean_message_mc), asociado a esa versión de stopwords.

IMPORTANTE: `id_sw` debe existir previamente en la tabla `stop_words`
(no se crea acá). Cada corrida limpia mensajes para UNA versión de
stopwords puntual.

Uso:
    python cleanMessage.py --id_sw 3              # procesa pendientes para id_sw=3
    python cleanMessage.py --id_sw 3 --force      # re-procesa TODOS para id_sw=3 (sobreescribe)
    python cleanMessage.py --id_sw 3 --dry-run    # muestra qué haría sin tocar la DB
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


def validate_id_sw(conn, id_sw: int):
    """Verifica que el id_sw exista en stop_words antes de seguir."""
    row = conn.execute(
        text("SELECT id_sw, version_sw FROM stop_words WHERE id_sw = :id_sw"),
        {"id_sw": id_sw},
    ).fetchone()
    if row is None:
        print(f"❌  No existe id_sw={id_sw} en la tabla stop_words. Abortando.")
        sys.exit(1)
    print(f"🔖  Usando stop_words id_sw={row[0]} (version_sw='{row[1]}')")


def fetch_messages(conn, id_sw: int, reprocess_all: bool) -> list[tuple]:
    """
    Devuelve lista de (id_m, message_m).

    - reprocess_all=False: solo los mensajes que TODAVÍA no tienen fila
      en messages_clean para este id_sw.
    - reprocess_all=True: TODOS los mensajes (se van a upsertear,
      sobreescribiendo si ya existían para este id_sw).
    """
    if reprocess_all:
        sql = "SELECT id_m, message_m FROM messages ORDER BY id_m"
        result = conn.execute(text(sql))
    else:
        sql = """
            SELECT m.id_m, m.message_m
            FROM messages m
            LEFT JOIN messages_clean mc
                   ON mc.id_m = m.id_m AND mc.id_sw = :id_sw
            WHERE mc.id_m IS NULL
            ORDER BY m.id_m
        """
        result = conn.execute(text(sql), {"id_sw": id_sw})
    return result.fetchall()


def update_batch(conn, batch: list[dict]):
    """
    Upsert de clean_message_mc para un lote de mensajes, para el id_sw
    incluido en cada dict del batch.
    """
    conn.execute(
        text("""
            INSERT INTO messages_clean (id_m, id_sw, clean_message_mc)
            VALUES (:id_m, :id_sw, :clean)
            ON DUPLICATE KEY UPDATE clean_message_mc = VALUES(clean_message_mc)
        """),
        batch,
    )


# ============================================================
# MAIN
# ============================================================

def main():
    parser = argparse.ArgumentParser(description="Limpia mensajes de la DB.")
    parser.add_argument(
        "--id_sw",
        type=int,
        required=True,
        help="ID de la versión de stop_words a usar (debe existir en la tabla stop_words)"
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Re-procesa TODOS los mensajes para este id_sw, incluso los ya limpiados (sobreescribe)"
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
        validate_id_sw(conn, args.id_sw)

        print("🔍  Consultando mensajes…")
        rows = fetch_messages(conn, args.id_sw, reprocess_all=args.force)

        if not rows:
            print("✅  No hay mensajes pendientes de limpiar para este id_sw.")
            return

        total   = len(rows)
        modo    = "todos (--force)" if args.force else "solo pendientes"
        print(f"📨  Mensajes a procesar: {total}  [{modo}]  id_sw={args.id_sw}")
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

            batch.append({"id_m": id_m, "id_sw": args.id_sw, "clean": clean})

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