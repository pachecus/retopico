"""Lo que va y viene del cluster: exportar una tarea e importar su resultado."""

import csv
import io
import json
import re
import shutil
import tempfile
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

import yaml
from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from fastapi.responses import Response, StreamingResponse
from sqlalchemy.orm import Session

from lib import prompts_llm
from lib.db_manager import crud
from lib.db_manager.database import get_session
from lib.resultado_modelo import (
    ErrorDeSalida, NOMBRE_ASIGNACIONES, NOMBRE_MANIFIESTO, NOMBRE_TOPICOS, leer_salida,
)

from alcance import _cobertura_de_run, _fechas_de_run, _generar_csv_mensajes
from dependencias import get_db
from serializadores import MODELOS_DIR
from lib.dominio.estados import FINISHED, INTERRUPTED

router = APIRouter()


@router.get("/runs/{id_r}/exportar/csv")
def exportar_run_csv(id_r: int, db: Session = Depends(get_db)):
    """
    CSV con el universo de mensajes que le corresponden a esta corrida —
    scope de `run.id_ss` + el rango de fechas, el filtro de idioma/confianza y
    los foros de `run.params_r` — para llevar al cluster junto con
    `GET /runs/{id_r}/exportar/yaml`.

    Mismo formato de columnas que `/mensajes/exportar` (`id_m`, `red_social`,
    `foro`, `thread`, `fecha`, `mensaje`): es justamente el contrato de CSV
    de entrada que espera `orchestrators/cluster/cluster_preprocessing`
    (`COLUMNAS_ENTRADA_REQUERIDAS`).
    """
    run = crud.obtener_run(db, id_r)
    if run is None:
        raise HTTPException(status_code=404, detail=f"Run {id_r} no encontrado")

    fecha_inicio, fecha_fin = _fechas_de_run(run)

    nombre_archivo = f"run_{id_r}_mensajes.csv"
    return StreamingResponse(
        _generar_csv_mensajes(
            fecha_inicio, fecha_fin, id_sm=None, id_ss=run.id_ss,
            **crud.run_language_filters(run),
            **crud.run_forum_filter(run),
        ),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{nombre_archivo}"'},
    )


@router.get("/runs/{id_r}/exportar/yaml")
def exportar_run_yaml(id_r: int, db: Session = Depends(get_db)):
    """
    YAML de configuración para correr esta `run` en el cluster: un bloque
    `run:` con los IDs que necesita `POST /runs/{id_r}/importar` para volver
    a encontrar esta fila, y (salvo que ya esté todo procesado) un bloque
    `pipeline:` en el mismo formato que ya entiende
    `orchestrators/cluster/cluster_preprocessing` (`from_file_steps`).

    `preprocesamiento_ya_aplicado` sale de `crud.cobertura_preprocesamiento`
    sobre el mismo scope que usa el CSV: si TODOS los mensajes del scope ya
    tienen `MessageVersion` para `run.id_pp`, no tiene sentido mandar un
    `pipeline:` para que el cluster reprocese — se omite esa clave entera y
    el flag queda en `true`. Con un scope vacío (`total == 0`) el flag queda
    en `false`: no hay nada "ya aplicado" sobre cero mensajes, y omitir
    `pipeline:` ahí dejaría un YAML sin ninguna instrucción útil.

    Nota: la lectura real de este flag del lado de un ejecutor de MODELO
    (`lib/nlp_processor`, todavía no existe) queda pendiente de confirmar
    con quien lo esté armando — ver el informe, sección de preguntas
    abiertas. `orchestrators/cluster/cluster_preprocessing` no lo lee (ver su
    README, "El bloque run: (opcional)").
    """
    run = crud.obtener_run(db, id_r)
    if run is None:
        raise HTTPException(status_code=404, detail=f"Run {id_r} no encontrado")

    ya_aplicado = _cobertura_de_run(db, run)["completo"]

    doc: dict[str, Any] = {
        "run": {
            "id_r": run.id_r,
            "desc_r": run.desc_r,
            "id_pp": run.id_pp,
            "id_ss": run.id_ss,
            "id_mi": run.id_mi,
            "preprocesamiento_ya_aplicado": ya_aplicado,
            "exportado_el": datetime.now().isoformat(timespec="seconds"),
        }
    }

    if run.id_mi is not None:
        # Lo que lee `orchestrators/cluster/cluster_modeling`: la instancia tal cual está
        # en la base, con sus params_mi sin tocar (los separa `separar_config`)...
        mi = run.model_instance_1
        params = dict(mi.params_mi or {})
        # ...salvo el prompt del modelo LLM: en la base es el id de un archivo del
        # catálogo (lib/prompts_llm), que el cluster no tiene porque no se versiona.
        # Va el prompt completo, que el modelo acepta en lugar del id.
        if isinstance(params.get("prompt"), str):
            try:
                params["prompt"] = prompts_llm.leer(params["prompt"])
            except (prompts_llm.PromptNoEncontrado, prompts_llm.PromptInvalido) as e:
                raise HTTPException(
                    status_code=409,
                    detail=f"La instancia '{mi.name_mi}' usa un prompt que no se puede exportar: {e}",
                )
        doc["modelo"] = {
            "nombre": mi.model_1.name_mdl,
            "id_mi": run.id_mi,
            "instancia": mi.name_mi,
            "entrenar": bool(run.is_training_r),
            "params": params,
        }
        if not run.is_training_r:
            # Para que `cluster/lanzar.sh` encuentre el modelo con el que se infiere.
            entrenamiento = mi.training_run_1
            if entrenamiento is None:
                raise HTTPException(
                    status_code=409,
                    detail=(
                        f"La corrida {id_r} es de inferencia, pero la instancia "
                        f"'{mi.name_mi}' no tiene ninguna corrida de entrenamiento."
                    ),
                )
            doc["modelo"]["run_entrenamiento"] = entrenamiento.id_r
            doc["modelo"]["entrenamiento_en_cluster"] = crud.es_run_de_cluster(entrenamiento)

    if not ya_aplicado:
        resultado = crud.obtener_pipeline_con_pasos(db, run.id_pp)
        if resultado is None:
            raise HTTPException(
                status_code=404, detail=f"El pipeline {run.id_pp} de esta corrida no existe"
            )
        pipeline, pasos = resultado

        steps = []
        for paso in pasos:
            params = dict(paso.params_p or {})
            if "modulo" not in params:
                # Mismo chequeo que hace from_db_steps/from_file_steps más
                # tarde: mejor fallar acá, al exportar, que mandar al
                # cluster un YAML que from_file_steps va a rechazar recién
                # al arrancar la corrida real.
                raise HTTPException(
                    status_code=409,
                    detail=(
                        f"El paso '{paso.name_p}' (id_p={paso.id_p}) del pipeline "
                        f"'{pipeline.name_pp}' no tiene 'modulo' en params_p; no se "
                        "puede exportar un YAML ejecutable para este pipeline."
                    ),
                )
            steps.append(params)

        doc["pipeline"] = {"name": pipeline.name_pp, "steps": steps}

    yaml_texto = yaml.safe_dump(doc, sort_keys=False, allow_unicode=True, default_flow_style=False)
    nombre_archivo = f"run_{id_r}_config.yaml"
    return Response(
        content=yaml_texto,
        media_type="application/x-yaml",
        headers={"Content-Disposition": f'attachment; filename="{nombre_archivo}"'},
    )


@router.post("/runs/{id_r}/importar")
async def importar_run(id_r: int, archivo: UploadFile = File(...), db: Session = Depends(get_db)):
    """
    Guarda en `message_versions` el CSV de `cluster_preprocessing` (`id_m` y
    `mensaje_procesado`). El resultado de un modelo va por `/importar/modelo`.

    El CSV no dice de qué corrida es, y sus textos se guardan como versiones del
    pipeline de esta: uno ajeno corrompe datos sin aviso. Antes de escribir se
    rechaza (409) si el nombre es `run_<ID>_...` de otra corrida, o si algún
    `id_m` cae fuera del alcance de esta (el mismo que arma el CSV de exportación).

    Solo cierra en FINISHED una corrida sin modelo. Una con modelo la cierra el
    import del .zip, que la exige en INTERRUPTED y con el preprocesamiento
    completo: por eso el CSV va primero y acá el estado no se toca. En una con
    modelo ya terminada también se acepta, para completar una que se cerró sin él.
    """
    run = crud.obtener_run(db, id_r)
    if run is None:
        raise HTTPException(status_code=404, detail=f"Run {id_r} no encontrado")

    # Ataja lo que el chequeo del alcance no ve: otra corrida con las mismas
    # fechas y otro pipeline. Un archivo renombrado no se puede juzgar.
    del_nombre = re.match(r"run_(\d+)_", Path(archivo.filename or "").name)
    if del_nombre and int(del_nombre.group(1)) != id_r:
        raise HTTPException(
            status_code=409,
            detail=(
                f"El archivo '{archivo.filename}' es de la corrida {del_nombre.group(1)}, "
                f"no de la {id_r}."
            ),
        )

    contenido = await archivo.read()
    try:
        texto = contenido.decode("utf-8")
    except UnicodeDecodeError as e:
        raise HTTPException(status_code=400, detail=f"El archivo no es UTF-8 válido: {e}")

    lector = csv.DictReader(io.StringIO(texto))
    columnas_requeridas = {"id_m", "mensaje_procesado"}
    if lector.fieldnames is None or not columnas_requeridas.issubset(lector.fieldnames):
        raise HTTPException(
            status_code=400,
            detail=(
                "El CSV tiene que traer las columnas 'id_m' y 'mensaje_procesado' "
                "(la salida de orchestrators/cluster/cluster_preprocessing). "
                f"Encontradas: {lector.fieldnames}."
            ),
        )

    filas: list[tuple[int, str]] = []
    for fila_num, fila in enumerate(lector, start=2):  # la 1 es el encabezado
        id_m_crudo = fila.get("id_m")
        if not id_m_crudo:
            continue
        try:
            id_m = int(id_m_crudo)
        except ValueError:
            raise HTTPException(
                status_code=400,
                detail=f"id_m inválido en la fila {fila_num}: {id_m_crudo!r}",
            )
        filas.append((id_m, fila.get("mensaje_procesado") or ""))

    TAMANO_LOTE = 2000
    ids = sorted({id_m for id_m, _ in filas})
    fecha_inicio, fecha_fin = _fechas_de_run(run)
    en_alcance = sum(
        crud.contar_ids_en_alcance(
            db, ids[i:i + TAMANO_LOTE], run.id_ss, fecha_inicio, fecha_fin,
            **crud.run_language_filters(run),
            **crud.run_forum_filter(run),
        )
        for i in range(0, len(ids), TAMANO_LOTE)
    )
    if en_alcance < len(ids):
        raise HTTPException(
            status_code=409,
            detail=(
                f"{len(ids) - en_alcance} de los {len(ids)} mensajes del CSV no son de "
                f"la corrida {id_r} (quedan fuera de sus fechas, snapshot, idioma o foros, o no "
                "están en esta base). "
                "¿Es el CSV de otra corrida? No se importó nada."
            ),
        )

    importados = 0
    try:
        for i in range(0, len(filas), TAMANO_LOTE):
            lote = filas[i:i + TAMANO_LOTE]
            crud.guardar_versiones_mensajes(db, run.id_pp, lote)
            importados += len(lote)

        con_modelo = run.id_mi is not None
        estado = run.status_r if con_modelo else FINISHED
        if not con_modelo:
            # El CSV no dice cuándo corrió: queda la hora del import.
            crud.registrar_ejecucion_cluster(db, id_r)
            crud.cerrar_run(db, id_r, FINISHED)
        db.commit()
    except HTTPException:
        db.rollback()
        raise
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=400, detail=f"Error al importar: {e}")

    if con_modelo and estado == INTERRUPTED:
        mensaje = (
            f"Se importaron {importados} versiones de mensajes. Ahora importá el .zip "
            "del modelo: cierra la corrida."
        )
    elif con_modelo:
        mensaje = f"Se importaron {importados} versiones de mensajes."
    else:
        mensaje = f"Se importaron {importados} versiones de mensajes; la corrida quedó FINISHED."
    return {"id_r": id_r, "importados": importados, "status_r": estado, "mensaje": mensaje}


@router.get("/runs/{id_r}/exportar/textos")
def exportar_run_textos(id_r: int, db: Session = Depends(get_db)):
    """
    CSV `id_m,mensaje_procesado,id_t` con los textos ya limpios de la corrida: la
    entrada de `cluster_modeling` cuando no hace falta preprocesar en el cluster.

    409 si el preprocesamiento está incompleto: el modelo correría sobre una parte
    de los mensajes. Ahí va el CSV crudo y el cluster preprocesa.
    """
    run = crud.obtener_run(db, id_r)
    if run is None:
        raise HTTPException(status_code=404, detail=f"Run {id_r} no encontrado")

    cobertura = _cobertura_de_run(db, run)
    if cobertura["total"] == 0:
        raise HTTPException(
            status_code=409,
            detail=f"La corrida {id_r} no tiene mensajes en su rango: no hay textos para exportar.",
        )
    if not cobertura["completo"]:
        raise HTTPException(
            status_code=409,
            detail=(
                f"Faltan preprocesar {cobertura['faltan']} de {cobertura['total']} mensajes de "
                f"la corrida {id_r}. Llevá al cluster el CSV de mensajes y la configuración: "
                "allá se preprocesa y después corre el modelo."
            ),
        )

    def generar():
        # Sesión propia, por el mismo motivo que `_generar_csv_mensajes`.
        session = next(get_session())
        buffer = io.StringIO()
        writer = csv.writer(buffer)
        try:
            corrida = crud.obtener_run(session, id_r)
            writer.writerow(["id_m", "mensaje_procesado", "id_t"])
            query = crud.mensajes_limpios_para_run(session, corrida).execution_options(stream_results=True)
            filas = 0
            for fila in query.yield_per(2000):
                writer.writerow([fila.id_m, fila.clean_message_mv, fila.id_t])
                filas += 1
                if filas % 500 == 0:
                    yield buffer.getvalue()
                    buffer.seek(0)
                    buffer.truncate(0)
            yield buffer.getvalue()
        finally:
            session.close()

    return StreamingResponse(
        generar(),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="run_{id_r}_textos.csv"'},
    )


def _inicio_del_manifiesto(manifiesto: dict) -> Optional[datetime]:
    """Cuándo arrancó el modelo en el cluster. None si el manifiesto no lo dice: no
    frena el import."""
    try:
        return datetime.fromisoformat(manifiesto["inicio"])
    except (KeyError, TypeError, ValueError):
        return None


def _leer_zip_de_resultado(contenido: bytes, destino: Path) -> None:
    """Saca del .zip los tres archivos del resultado y los deja en `destino`.

    Acepta los archivos en la raíz del zip o dentro de una carpeta (lo que pasa al
    comprimir la carpeta entera). No extrae nada más: si el zip trae el modelo o
    los embeddings, se ignoran. Lee por nombre en vez de `extractall`, así un zip
    con rutas raras no puede escribir fuera de `destino`.
    """
    try:
        zf = zipfile.ZipFile(io.BytesIO(contenido))
    except zipfile.BadZipFile:
        raise HTTPException(status_code=400, detail="El archivo no es un .zip válido.")
    with zf:
        manifiestos = [n for n in zf.namelist() if n.rsplit("/", 1)[-1] == NOMBRE_MANIFIESTO]
        if len(manifiestos) != 1:
            raise HTTPException(
                status_code=400,
                detail=(
                    f"El zip tiene que traer un solo {NOMBRE_MANIFIESTO} (la carpeta de "
                    f"resultado de cluster_modeling); trae {len(manifiestos)}."
                ),
            )
        prefijo = manifiestos[0][: -len(NOMBRE_MANIFIESTO)]
        for nombre in (NOMBRE_MANIFIESTO, NOMBRE_TOPICOS, NOMBRE_ASIGNACIONES):
            try:
                (destino / nombre).write_bytes(zf.read(prefijo + nombre))
            except KeyError:
                raise HTTPException(status_code=400, detail=f"Al zip le falta {prefijo + nombre}.")


@router.post("/runs/{id_r}/importar/modelo-entrenado")
def importar_modelo_entrenado(id_r: int, archivo: UploadFile = File(...), db: Session = Depends(get_db)):
    """
    Trae a esta PC el modelo que entrenó la corrida en el cluster
    (`run_<ID>_modelo_entrenado.zip`) y lo deja donde lo busca el orquestador
    local, reemplazando el que hubiera.

    `def` y no `async def`: copiar un modelo grande no frena al resto de la API.
    """
    run = crud.obtener_run(db, id_r)
    if run is None:
        raise HTTPException(status_code=404, detail=f"Run {id_r} no encontrado")
    if run.id_mi is None or not run.is_training_r:
        raise HTTPException(
            status_code=409,
            detail=f"La corrida {id_r} no es de entrenamiento: no dejó un modelo entrenado.",
        )

    try:
        zf = zipfile.ZipFile(io.BytesIO(archivo.file.read()))
    except zipfile.BadZipFile:
        raise HTTPException(status_code=400, detail="El archivo no es un .zip válido.")
    with zf, tempfile.TemporaryDirectory() as tmp:
        nombres = zf.namelist()
        if NOMBRE_MANIFIESTO not in nombres:
            raise HTTPException(
                status_code=400,
                detail=(
                    f"Al zip le falta {NOMBRE_MANIFIESTO}: tiene que ser el "
                    "run_<ID>_modelo_entrenado.zip del cluster."
                ),
            )
        manifiesto = json.loads(zf.read(NOMBRE_MANIFIESTO))
        modelo = manifiesto.get("modelo") or {}
        id_r_manifiesto = (manifiesto.get("run") or {}).get("id_r")
        nombre_mdl = run.model_instance_1.model_1.name_mdl
        if id_r_manifiesto != id_r or str(modelo.get("nombre", "")).lower() != nombre_mdl.lower():
            raise HTTPException(
                status_code=409,
                detail=(
                    f"No corresponde a esta corrida: el modelo es de {modelo.get('nombre')!r}, "
                    f"entrenado por la corrida {id_r_manifiesto}."
                ),
            )

        if "modelo.pkl" in nombres:
            temporal = Path(tmp) / "modelo.pkl"
            temporal.write_bytes(zf.read("modelo.pkl"))
            destino = MODELOS_DIR / f"modelo_{run.id_mi}.pkl"
        else:
            internos = [n for n in nombres if n.startswith("modelo/") and not n.endswith("/")]
            if not internos:
                raise HTTPException(status_code=400, detail="El zip no trae modelo.pkl ni una carpeta modelo/.")
            temporal = Path(tmp) / "modelo"
            for nombre in internos:
                relativo = Path(nombre).relative_to("modelo")
                # Que nada se escriba fuera de la carpeta.
                if relativo.is_absolute() or ".." in relativo.parts:
                    raise HTTPException(status_code=400, detail=f"Ruta inválida en el zip: {nombre}")
                (temporal / relativo).parent.mkdir(parents=True, exist_ok=True)
                (temporal / relativo).write_bytes(zf.read(nombre))
            destino = MODELOS_DIR / f"modelo_{run.id_mi}"

        # Se arma al lado y después se reemplaza: un import cortado no deja un
        # modelo roto donde lo busca el orquestador.
        MODELOS_DIR.mkdir(parents=True, exist_ok=True)
        nuevo = destino.with_name(destino.name + ".nuevo")
        if nuevo.is_dir():
            shutil.rmtree(nuevo)
        elif nuevo.exists():
            nuevo.unlink()
        shutil.move(str(temporal), str(nuevo))
        if destino.is_dir():
            shutil.rmtree(destino)
        elif destino.exists():
            destino.unlink()
        nuevo.rename(destino)

    return {
        "id_r": id_r,
        "id_mi": run.id_mi,
        "status_r": run.status_r,
        "mensaje": (
            f"El modelo de la instancia '{run.model_instance_1.name_mi}' quedó en esta PC: "
            "sus inferencias ya pueden correr acá."
        ),
    }


@router.post("/runs/{id_r}/importar/modelo")
def importar_resultado_modelo(id_r: int, archivo: UploadFile = File(...), db: Session = Depends(get_db)):
    """
    Recibe la carpeta de resultado de `orchestrators/cluster/cluster_modeling`
    comprimida en un .zip, la guarda en `dynamic_topics`, `message_dt` y (si la
    instancia tiene `derivar_hilos`, por defecto sí) `thread_dt`, y cierra la
    corrida en FINISHED.

    Usa `crud.guardar_resultado_modelo`, la misma función que usa el orquestador
    local: un resultado importado queda igual que uno corrido acá.

    Se niega (409) si la corrida no es del cluster (`for_cluster`) o no está en
    INTERRUPTED, que es donde espera una corrida del cluster: una en READY o
    RUNNING la puede estar corriendo el orquestador local, y los dos resultados se
    mezclarían. También si el resultado no es de esta corrida: otro modelo, otro
    tipo (entrenamiento o inferencia), otro `id_r` en el manifiesto, o una corrida
    que ya tiene tópicos. Y si a la corrida le falta preprocesamiento: cerrarla
    escondería el import del CSV y la dejaría con tópicos pero sin sus textos.

    Es `def` y no `async def`: la inserción puede tardar y así corre en el pool de
    hilos, sin bloquear el resto de la API mientras tanto.
    """
    run = crud.obtener_run(db, id_r)
    if run is None:
        raise HTTPException(status_code=404, detail=f"Run {id_r} no encontrado")
    if run.id_mi is None:
        raise HTTPException(
            status_code=409,
            detail="Esta corrida es de sólo preprocesamiento: su resultado se importa con /runs/{id_r}/importar.",
        )
    if not crud.es_run_de_cluster(run):
        raise HTTPException(
            status_code=409,
            detail=(
                f"La corrida {id_r} no está marcada para el cluster: la ejecuta el orquestador "
                "local. Para importar un resultado, encolá la tarea con 'Ejecutar en el cluster'."
            ),
        )
    if run.status_r != INTERRUPTED:
        raise HTTPException(
            status_code=409,
            detail=(
                f"La corrida {id_r} está en {run.status_r}: una corrida del cluster espera el "
                "resultado en INTERRUPTED."
            ),
        )
    if crud.contar_topicos_de_run(db, id_r):
        raise HTTPException(
            status_code=409,
            detail=f"La corrida {id_r} ya tiene tópicos guardados. Para otro resultado, encolá otra corrida.",
        )
    cobertura = _cobertura_de_run(db, run)
    if cobertura["faltan"]:
        raise HTTPException(
            status_code=409,
            detail=(
                "Importá primero el CSV procesado: a la corrida le faltan "
                f"{cobertura['faltan']} de {cobertura['total']} mensajes preprocesados."
            ),
        )

    contenido = archivo.file.read()
    with tempfile.TemporaryDirectory() as tmp:
        _leer_zip_de_resultado(contenido, Path(tmp))
        try:
            salida = leer_salida(tmp)
        except ErrorDeSalida as e:
            raise HTTPException(status_code=400, detail=str(e))

    manifiesto = salida.manifiesto
    mi = run.model_instance_1
    modelo = manifiesto.get("modelo") or {}
    entrena = bool(modelo.get("entrenar", True))
    problemas = []
    if str(modelo.get("nombre", "")).strip().lower() != mi.model_1.name_mdl.strip().lower():
        problemas.append(f"el resultado es de {modelo.get('nombre')!r} y la corrida usa {mi.model_1.name_mdl!r}")
    if entrena != bool(run.is_training_r):
        problemas.append(
            f"el resultado es de {'entrenamiento' if entrena else 'inferencia'} y la corrida "
            f"es de {'entrenamiento' if run.is_training_r else 'inferencia'}"
        )
    id_r_manifiesto = (manifiesto.get("run") or {}).get("id_r")
    if id_r_manifiesto is not None and id_r_manifiesto != id_r:
        problemas.append(f"el resultado se exportó para la corrida {id_r_manifiesto}")
    if problemas:
        raise HTTPException(status_code=409, detail="No corresponde a esta corrida: " + "; ".join(problemas) + ".")

    # `derivar_hilos` se lee de la instancia en la base, que es la fuente de verdad,
    # con las reglas de `separar_config`: verdadero salvo que diga false, y siempre
    # verdadero con `unidad = "hilo"`. Se replican porque la API no importa
    # `lib.nlp_processor` (su imagen no tiene numpy).
    params = mi.params_mi or {}
    derivar_hilos = params.get("unidad") == "hilo" or params.get("derivar_hilos", True) is not False
    try:
        guardados = crud.guardar_resultado_modelo(
            db, id_r, salida.topicos, salida.asignaciones, derivar_hilos=derivar_hilos,
        )
        crud.registrar_ejecucion_cluster(db, id_r, _inicio_del_manifiesto(manifiesto))
        crud.cerrar_run(db, id_r, FINISHED)
        db.commit()
    except ValueError as e:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=400, detail=f"Error al importar: {type(e).__name__}: {e}")

    return {
        "id_r": id_r,
        **guardados,
        "outliers": manifiesto.get("outliers"),
        "status_r": FINISHED,
        "mensaje": (
            f"Se importaron {guardados['topicos']} tópicos y {guardados['asig_mensajes']} "
            f"asignaciones de mensajes ({guardados['asig_hilos']} de hilos); la corrida quedó FINISHED."
        ),
    }
