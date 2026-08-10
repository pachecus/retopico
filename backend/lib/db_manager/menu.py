import sys

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from .database import engine, check_connection

# Los menús imprimen emojis. En Windows, cuando la salida se redirige a un
# archivo o a otro proceso, Python usa cp1252 y cualquier emoji corta el
# programa con UnicodeEncodeError.
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

check_connection()

# ============================================================
# HELPERS
# ============================================================

def _ejecutar(query_string, params=None):
    """Ejecuta una query y devuelve (keys, rows). Maneja errores."""
    try:
        with engine.connect() as conn:
            result = conn.execute(text(query_string), params or {})
            if result.returns_rows:
                rows = result.fetchall()
                return list(result.keys()), rows
            return [], []
    except SQLAlchemyError as e:
        print(f"\n❌ Error de SQL: {e}")
        return [], []


def _imprimir_tabla(keys, rows, max_col=40):
    """Imprime resultados en formato tabla con columnas alineadas."""
    if not rows:
        print("\n  (sin resultados)")
        return

    # Calcular ancho de cada columna
    anchos = [min(max(len(str(k)), max(len(str(r[i])) for r in rows)), max_col)
              for i, k in enumerate(keys)]

    sep   = "+-" + "-+-".join("-" * a for a in anchos) + "-+"
    fmt   = "| " + " | ".join(f"{{:<{a}}}" for a in anchos) + " |"

    print(f"\n  {sep}")
    print(f"  {fmt.format(*[str(k)[:max_col] for k in keys])}")
    print(f"  {sep}")
    for row in rows:
        print(f"  {fmt.format(*[str(v)[:max_col] if v is not None else 'NULL' for v in row])}")
    print(f"  {sep}")
    print(f"  {len(rows)} fila(s)\n")


def _elegir(prompt, opciones: list) -> str | None:
    """Muestra lista numerada y devuelve el valor elegido o None si cancela."""
    for i, op in enumerate(opciones, 1):
        print(f"  {i}. {op}")
    raw = input(f"\n{prompt} (0 para cancelar): ").strip()
    if raw == "0" or not raw:
        return None
    try:
        idx = int(raw) - 1
        if 0 <= idx < len(opciones):
            return opciones[idx]
    except ValueError:
        pass
    print("  Opción inválida.")
    return None


# ============================================================
# OPCIONES DEL MENÚ
# ============================================================

def op_resumen():
    """Resumen general: cuántos registros hay en cada tabla clave."""
    print("\n📊  RESUMEN DE social_media_db")
    queries = [
        ("social_media",   "SELECT id_sm, name_sm FROM social_media ORDER BY id_sm"),
        ("forum",          "SELECT COUNT(*) AS total_foros FROM forum"),
        ("thread",         "SELECT COUNT(*) AS total_threads FROM thread"),
        ("messages",       "SELECT COUNT(*) AS total_mensajes FROM messages"),
        ("dynamic_topics", "SELECT COUNT(*) AS total_topics FROM dynamic_topics"),
    ]
    for nombre, q in queries:
        keys, rows = _ejecutar(q)
        print(f"\n  [{nombre}]")
        _imprimir_tabla(keys, rows)


def op_ver_foros():
    """Lista todos los foros con su red social y cantidad de threads."""
    print("\n📋  FOROS")
    keys, rows = _ejecutar("""
        SELECT
            f.id_f,
            sm.name_sm        AS red_social,
            f.name_f          AS foro,
            COUNT(t.id_t)     AS threads,
            f.last_update_f   AS ultima_actualizacion
        FROM forum f
        JOIN social_media sm ON sm.id_sm = f.id_sm
        LEFT JOIN thread t   ON t.id_f  = f.id_f
        GROUP BY f.id_f, sm.name_sm, f.name_f, f.last_update_f
        ORDER BY f.id_f
    """)
    _imprimir_tabla(keys, rows)


def op_ver_threads():
    """Elige un foro y lista sus threads con cantidad de mensajes."""
    print("\n🧵  THREADS POR FORO")

    # Mostrar foros disponibles
    keys, rows = _ejecutar("""
        SELECT f.id_f, CONCAT('[', sm.name_sm, '] ', f.name_f) AS foro
        FROM forum f
        JOIN social_media sm ON sm.id_sm = f.id_sm
        ORDER BY f.id_f
    """)
    if not rows:
        print("  No hay foros en la DB.")
        return

    print()
    nombres = [row[1] for row in rows]
    eleccion = _elegir("Elegí un foro", nombres)
    if eleccion is None:
        return

    id_f = rows[nombres.index(eleccion)][0]

    keys2, rows2 = _ejecutar("""
        SELECT
            t.id_t,
            t.name_t                AS thread,
            COUNT(m.id_m)           AS mensajes,
            MIN(m.date_m)           AS primer_mensaje,
            MAX(m.date_m)           AS ultimo_mensaje,
            t.last_update_t         AS ultima_actualizacion
        FROM thread t
        LEFT JOIN messages m ON m.id_t = t.id_t
        WHERE t.id_f = :id_f
        GROUP BY t.id_t, t.name_t, t.last_update_t
        ORDER BY ultimo_mensaje DESC
    """, {"id_f": id_f})
    _imprimir_tabla(keys2, rows2)


def op_ver_mensajes():
    """Elige un thread y muestra sus mensajes paginados de a 20."""
    print("\n💬  MENSAJES POR THREAD")

    # Elegir foro
    _, foros = _ejecutar("""
        SELECT f.id_f, CONCAT('[', sm.name_sm, '] ', f.name_f)
        FROM forum f JOIN social_media sm ON sm.id_sm = f.id_sm ORDER BY f.id_f
    """)
    if not foros:
        print("  No hay foros en la DB.")
        return

    nombres_foros = [r[1] for r in foros]
    elec_foro = _elegir("Elegí un foro", nombres_foros)
    if elec_foro is None:
        return
    id_f = foros[nombres_foros.index(elec_foro)][0]

    # Elegir thread
    _, threads = _ejecutar(
        "SELECT id_t, name_t FROM thread WHERE id_f = :id_f ORDER BY last_update_t DESC",
        {"id_f": id_f}
    )
    if not threads:
        print("  Este foro no tiene threads.")
        return

    nombres_threads = [r[1] for r in threads]
    elec_thread = _elegir("Elegí un thread", nombres_threads)
    if elec_thread is None:
        return
    id_t = threads[nombres_threads.index(elec_thread)][0]

    # Paginar mensajes. 'mensaje' es el texto original (siempre existe);
    # 'mensaje_limpio' es la versión más reciente en message_versions, si
    # ya se corrió el preprocesamiento para ese mensaje (puede ser NULL).
    PAGE = 20
    offset = 0
    while True:
        keys, rows = _ejecutar("""
            SELECT
                m.id_m,
                m.date_m,
                m.message_m AS mensaje,
                (
                    SELECT mv.clean_message
                    FROM message_versions mv
                    JOIN stop_words sw ON sw.id_sw = mv.id_sw
                    WHERE mv.id_m = m.id_m
                    ORDER BY sw.date_sw DESC
                    LIMIT 1
                ) AS mensaje_limpio
            FROM messages m
            WHERE m.id_t = :id_t
            ORDER BY m.date_m ASC
            LIMIT :lim OFFSET :off
        """, {"id_t": id_t, "lim": PAGE, "off": offset})
        _imprimir_tabla(keys, rows)

        if len(rows) < PAGE:
            print("  (fin del thread)")
            break

        sig = input("  [Enter] ver más  |  [s] salir: ").strip().lower()
        if sig == "s":
            break
        offset += PAGE


def op_buscar_mensajes():
    """Busca texto en el mensaje original (message_m) y muestra resultados."""
    print("\n🔍  BUSCAR EN MENSAJES")
    termino = input("  Texto a buscar (sin %): ").strip()
    if not termino:
        return

    keys, rows = _ejecutar("""
        SELECT
            m.id_m,
            sm.name_sm      AS red_social,
            f.name_f        AS foro,
            t.name_t        AS thread,
            m.date_m        AS fecha,
            m.message_m     AS mensaje
        FROM messages m
        JOIN thread t       ON t.id_t  = m.id_t
        JOIN forum f        ON f.id_f  = t.id_f
        JOIN social_media sm ON sm.id_sm = f.id_sm
        WHERE m.message_m LIKE :patron
        ORDER BY m.date_m DESC
        LIMIT 50
    """, {"patron": f"%{termino}%"})
    _imprimir_tabla(keys, rows, max_col=60)


def op_consola():
    """Consola SQL libre para debug."""
    print("\n" + f"{'─'*20} MODO DEBUG {'─'*20}")
    print("  Escribe cualquier SQL. 'salir' para volver al menú.")
    while True:
        user_sql = input("\n  mariadb> ").strip()
        if user_sql.lower() == "salir":
            break
        if not user_sql:
            continue
        keys, rows = _ejecutar(user_sql)
        if keys:
            _imprimir_tabla(keys, rows)
        else:
            print("  ✅ Ejecutado.")


# ============================================================
# MENÚ PRINCIPAL
# ============================================================

OPCIONES = [
    ("📊  Resumen general",                   op_resumen),
    ("📋  Ver foros",                          op_ver_foros),
    ("🧵  Ver threads de un foro",             op_ver_threads),
    ("💬  Ver mensajes de un thread",          op_ver_mensajes),
    ("🔍  Buscar texto en mensajes",           op_buscar_mensajes),
    ("🛠️   Consola SQL (debug)",               op_consola),
    ("👋  Salir",                              None),
]

def menu():
    while True:
        print("\n" + "="*45)
        print("   social_media_db — MENÚ DE EXPLORACIÓN")
        print("="*45)
        for i, (label, _) in enumerate(OPCIONES, 1):
            print(f"  {i}. {label}")
        print("="*45)

        raw = input("Opción: ").strip()
        try:
            idx = int(raw) - 1
            if not (0 <= idx < len(OPCIONES)):
                raise ValueError
        except ValueError:
            print("\n❌ Opción no válida.")
            continue

        label, fn = OPCIONES[idx]
        if fn is None:
            print("\n👋 ¡Hasta luego!")
            break
        fn()

if __name__ == "__main__":
    menu()
