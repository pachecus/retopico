"""Transferencia del corpus entre bases: un `.zip` que se exporta y se importa.

**El proceso completo —los dos lados, las guardas y por qué es seguro— está en
`corpus_io.md`, al lado de este archivo.** Acá va sólo lo que hace falta para
leer el código.

    python -m lib.db_manager.corpus_io exportar --snapshot 7
    python -m lib.db_manager.corpus_io exportar --snapshot 8 --desde 7
    python -m lib.db_manager.corpus_io importar corpus_ss7_20260923.zip
    python -m lib.db_manager.corpus_io verificar

El contrato, que es de donde sale cada decisión de acá abajo:

    El corpus tiene un único escritor —la máquina que recolecta—, así que sus ids
    son autoritativos y no hay nada que renumerar. El import es un upsert por
    clave primaria: inserta lo nuevo, refresca los campos mutables de lo que ya
    está, y NO renumera, NO borra, y NO toca ninguna tabla de análisis.

Dos cosas que conviene tener presentes al tocar este módulo:

- **El export se ancla a un snapshot** porque `msg_qtty_ss` es el conteo al
  congelar, y comparar contra él verifica la copia de forma exacta. Un snapshot
  al que le falta un mensaje devuelve menos filas en un `run` sin dar ningún
  error, y eso es el modo de falla que todo esto existe para evitar.
- **Este módulo vive dentro de `db_manager`**, así que puede usar los modelos y
  la sesión directamente. La escritura sigue pasando por `crud`, que es donde
  están las primitivas (`upsert_filas`, `mensajes_hasta`, `verificar_snapshot`).
"""

import argparse
import gzip
import json
import sys
import zipfile
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

from sqlalchemy import text

from . import crud
from .database import SessionLocal, check_connection
from .models import Config, Forum, Message, Snapshot, SocialMedia, Thread

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

# Orden de dependencias: `forum` apunta a `social_media`, `thread` a `forum`,
# `messages` a `thread`. Importar al revés fallaría por FK. `config` y `snapshot`
# no dependen de nadie, pero `snapshot` va último porque su verificación necesita
# los mensajes ya adentro.
TABLAS = [
    ("config", Config),
    ("social_media", SocialMedia),
    ("forum", Forum),
    ("thread", Thread),
    ("messages", Message),
    ("snapshot", Snapshot),
]

# Filas por lote al importar mensajes. Un INSERT ... ON DUPLICATE KEY UPDATE de
# 5.000 filas entra cómodo en el max_allowed_packet por defecto.
LOTE = 5_000

MANIFIESTO = "manifiesto.json"

# Dónde caen los exports cuando no se pasa --salida. Al lado del módulo y no en el
# directorio actual: así queda en el mismo lugar se invoque desde donde se invoque
# (host o contenedor, que ve `lib/` por bind mount), igual que los backups.
EXPORT_DIR = Path(__file__).resolve().parent / "exports"


def _n(valor) -> str:
    """Un entero con puntos de millar. Se formatea el número y no la frase: un
    `.replace(",", ".")` sobre el string entero también se come las comas del
    texto, y "1.218.575 clasificados. 0 sin resolver" se lee como dos oraciones.
    """
    return f"{int(valor):,}".replace(",", ".")


def _serializable(valor):
    """Lo que `json` no sabe escribir por su cuenta."""
    if isinstance(valor, (datetime, date)):
        return valor.isoformat()
    if isinstance(valor, Decimal):
        return float(valor)
    if isinstance(valor, bytes):
        return valor.decode("utf-8", errors="replace")
    return valor


def _fila_a_dict(fila, modelo) -> dict:
    return {c.name: _serializable(getattr(fila, c.name))
            for c in modelo.__table__.columns}


def _revision_alembic(session) -> str | None:
    """En qué revisión está esta base. Va en el manifiesto para que un import
    contra otro esquema falle en vez de funcionar a medias."""
    try:
        return session.execute(text("SELECT version_num FROM alembic_version")).scalar()
    except Exception:
        return None


# ── Exportar ─────────────────────────────────────────────────────────────────

def exportar(id_ss: int, desde_ss: int | None = None,
             destino: Path | None = None) -> Path:
    """Escribe el `.zip` del corpus hasta el corte de un snapshot.

    El export se ancla a un snapshot y no a "todo lo que hay ahora" porque un
    snapshot es un corte reproducible **y** trae su propio conteo para verificar
    del otro lado. Sin snapshot no hay nada contra qué comparar, así que se exige.

    Con `desde_ss`, los mensajes van sólo desde el corte de ese snapshot: el
    tramo nuevo. El resto de las tablas viaja completo igual — son chicas y sus
    campos mutan.
    """
    check_connection()

    with SessionLocal() as session:
        snap = session.get(Snapshot, id_ss)
        if snap is None:
            raise SystemExit(f"No existe el snapshot {id_ss}. "
                             f"Creá uno antes de exportar: el corte y el conteo "
                             f"que trae son lo que permite verificar la copia.")

        desde_id = 0
        snap_previo = None
        if desde_ss is not None:
            snap_previo = session.get(Snapshot, desde_ss)
            if snap_previo is None:
                raise SystemExit(f"No existe el snapshot {desde_ss}.")
            if snap_previo.max_id_m_ss > snap.max_id_m_ss:
                raise SystemExit(
                    f"El snapshot {desde_ss} corta más adelante que el {id_ss}: "
                    f"el incremental iría para atrás.")
            desde_id = int(snap_previo.max_id_m_ss)

        hasta_id = int(snap.max_id_m_ss)
        modo = "completo" if desde_ss is None else "incremental"

        if destino is None:
            EXPORT_DIR.mkdir(parents=True, exist_ok=True)
            destino = EXPORT_DIR / f"corpus_ss{id_ss}_{datetime.now():%Y%m%d_%H%M%S}.zip"

        filas_por_tabla = {}
        print(f"Exportando hasta id_m={_n(hasta_id)} "
              f"(snapshot {id_ss}, {modo})")

        with zipfile.ZipFile(destino, "w", zipfile.ZIP_DEFLATED) as zf:
            for nombre, modelo in TABLAS:
                if nombre == "messages":
                    filas_por_tabla[nombre] = _escribir_mensajes(
                        zf, session, hasta_id, desde_id)
                    continue
                if nombre == "snapshot":
                    datos = crud.snapshots_hasta(session, hasta_id)
                else:
                    datos = session.query(modelo).all()
                filas_por_tabla[nombre] = _escribir_tabla(
                    zf, nombre, modelo, datos)

            manifiesto = {
                "generado": datetime.now().isoformat(timespec="seconds"),
                "alembic": _revision_alembic(session),
                "modo": modo,
                "snapshot": {
                    "id_ss": snap.id_ss, "name_ss": snap.name_ss,
                    "max_id_m_ss": hasta_id,
                    "msg_qtty_ss": int(snap.msg_qtty_ss or 0),
                },
                "desde_snapshot": None if snap_previo is None else {
                    "id_ss": snap_previo.id_ss,
                    "max_id_m_ss": int(snap_previo.max_id_m_ss),
                },
                "filas": filas_por_tabla,
            }
            zf.writestr(MANIFIESTO, json.dumps(manifiesto, ensure_ascii=False,
                                               indent=2))

    print(f"\nListo: {destino}  "
          f"({destino.stat().st_size / 1e6:.1f} MB)")
    for nombre, n in filas_por_tabla.items():
        print(f"  {nombre:14} {_n(n):>12}")
    return destino


def _escribir_tabla(zf, nombre, modelo, filas) -> int:
    with zf.open(f"{nombre}.jsonl", "w") as bruto:
        with gzip.GzipFile(fileobj=bruto, mode="wb", mtime=0) as gz:
            for fila in filas:
                linea = json.dumps(_fila_a_dict(fila, modelo), ensure_ascii=False)
                gz.write((linea + "\n").encode("utf-8"))
    return len(filas)


def _escribir_mensajes(zf, session, hasta_id: int, desde_id: int) -> int:
    """Los mensajes van paginados por id: son millones y no entran en memoria."""
    total = 0
    cursor = desde_id
    with zf.open("messages.jsonl", "w") as bruto:
        with gzip.GzipFile(fileobj=bruto, mode="wb", mtime=0) as gz:
            while True:
                lote = crud.mensajes_hasta(session, hasta_id, cursor, LOTE * 10)
                if not lote:
                    break
                for fila in lote:
                    linea = json.dumps(_fila_a_dict(fila, Message),
                                       ensure_ascii=False)
                    gz.write((linea + "\n").encode("utf-8"))
                cursor = int(lote[-1].id_m)
                total += len(lote)
                print(f"  messages {_n(total):>12}", flush=True)
    return total


# ── Importar ─────────────────────────────────────────────────────────────────

def _leer_jsonl(zf, nombre):
    """Las filas de una tabla del zip, de a una."""
    try:
        bruto = zf.open(f"{nombre}.jsonl")
    except KeyError:
        return
    with bruto, gzip.GzipFile(fileobj=bruto, mode="rb") as gz:
        for linea in gz:
            linea = linea.strip()
            if linea:
                yield json.loads(linea)


def importar(archivo: Path) -> None:
    """Mete el corpus de un `.zip` en esta base, sin tocar nada del análisis."""
    check_connection()

    with zipfile.ZipFile(archivo) as zf, SessionLocal() as session:
        manifiesto = json.loads(zf.read(MANIFIESTO))

        local = _revision_alembic(session)
        if manifiesto.get("alembic") != local:
            raise SystemExit(
                f"El archivo se generó con el esquema en "
                f"{manifiesto.get('alembic')} y esta base está en {local}. "
                f"Corré `alembic upgrade head` antes de importar: con otro "
                f"esquema el import entra a medias y no se nota.")

        previo = manifiesto.get("desde_snapshot")
        if previo is not None:
            faltan = _falta_el_tramo_anterior(session, previo)
            if faltan:
                raise SystemExit(
                    f"Este archivo es incremental: arranca despues de "
                    f"id_m={_n(previo['max_id_m_ss'])} y en esta base ese "
                    f"tramo está incompleto ({faltan}). Importá primero el "
                    f"archivo anterior.")

        print(f"Importando {archivo.name} "
              f"(modo {manifiesto['modo']}, esquema {local})")

        for nombre, modelo in TABLAS:
            escritas = 0
            lote = []
            for fila in _leer_jsonl(zf, nombre):
                lote.append(fila)
                if len(lote) >= LOTE:
                    escritas += crud.upsert_filas(session, modelo, lote)
                    session.commit()
                    lote = []
                    print(f"  {nombre:14} {_n(escritas):>12}", flush=True)
            if lote:
                escritas += crud.upsert_filas(session, modelo, lote)
                session.commit()
            print(f"  {nombre:14} {_n(escritas):>12}  ok")

    print()
    verificar()


def _falta_el_tramo_anterior(session, previo: dict) -> str | None:
    """Si el snapshot anterior no está o no cierra, el incremental no aplica."""
    resultado = crud.verificar_snapshot(session, previo["id_ss"])
    if resultado is None:
        return f"no está el snapshot {previo['id_ss']}"
    esperados, presentes = resultado
    if presentes < esperados:
        return f"faltan {_n(esperados - presentes)} mensajes"
    return None


# ── Verificar ────────────────────────────────────────────────────────────────

def verificar() -> bool:
    """Compara cada snapshot contra su propio conteo. True si todos cierran."""
    check_connection()
    with SessionLocal() as session:
        snaps = crud.listar_snapshots(session)
        if not snaps:
            print("No hay snapshots en esta base: nada que verificar.")
            return True

        todo_bien = True
        print("Snapshots:")
        for snap in snaps:
            esperados, presentes = crud.verificar_snapshot(session, snap.id_ss)
            if presentes >= esperados:
                estado = "ok"
            else:
                estado = f"INCOMPLETO, faltan {_n(esperados - presentes)}"
                todo_bien = False
            print(f"  id {snap.id_ss:<4} {str(snap.name_ss)[:28]:28} "
                  f"corte={_n(snap.max_id_m_ss):>12}  "
                  f"esperados={_n(esperados):>11}  "
                  f"presentes={_n(presentes):>11}  {estado}")

        if not todo_bien:
            print("\nUn snapshot incompleto NO se puede usar para un run: "
                  "devolvería menos mensajes que en el origen, sin avisar.")
    return todo_bien


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Exporta e importa el corpus entre bases.")
    sub = parser.add_subparsers(dest="accion", required=True)

    exp = sub.add_parser("exportar", help="escribe un .zip con el corpus")
    exp.add_argument("--snapshot", type=int, required=True,
                     help="snapshot que define el corte a exportar")
    exp.add_argument("--desde", type=int, default=None,
                     help="snapshot anterior: manda sólo los mensajes nuevos")
    exp.add_argument("--salida", type=Path, default=None,
                     help="ruta del zip (default: exports/corpus_ssN_<fecha>.zip)")

    imp = sub.add_parser("importar", help="mete el corpus de un .zip en esta base")
    imp.add_argument("archivo", type=Path)

    sub.add_parser("verificar", help="chequea cada snapshot contra su conteo")

    args = parser.parse_args()
    if args.accion == "exportar":
        exportar(args.snapshot, args.desde, args.salida)
    elif args.accion == "importar":
        importar(args.archivo)
    else:
        raise SystemExit(0 if verificar() else 1)


if __name__ == "__main__":
    main()
