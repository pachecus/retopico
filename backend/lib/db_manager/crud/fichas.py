"""La ficha de un run y los runs importados (`imported_run`)."""

from datetime import datetime

from sqlalchemy import func
from sqlalchemy.orm import Session, defer

from ..models import DynamicTopic, Forum, ImportedRun, Run, Snapshot, SocialMedia
from .versiones import run_forum_filter
from .pipelines import obtener_pipeline_con_pasos
from .usuarios import local_user_name
from .runs import obtener_run
from .evaluaciones import list_evaluation_methods, list_evaluations
from ...dominio.estados import FINISHED


# ============================================================
# IMPORTED RUN
# ============================================================

# Compartir un run entre bases. De un lado se arma su ficha (con qué se hizo y
# qué dieron sus evaluaciones); del otro se guarda en `imported_run`, que no
# depende de nada de la base que importa. Las claves de la ficha son los
# nombres de las columnas de donde sale cada dato. Ver "Compartir un run" en el
# README de `lib/evaluation`.

# Se sube cuando cambie la forma de la ficha, para poder leer las ya guardadas.
FICHA_VERSION = 1


class FichaConflict(ValueError):
    """La ficha está bien formada, pero esta base no la puede recibir."""


class MissingMethods(FichaConflict):
    """La ficha trae evaluaciones de métodos que no están en el catálogo."""


def _iso(moment: datetime | None) -> str | None:
    return moment.isoformat(sep=" ", timespec="seconds") if moment else None


# --- Lectura: la ficha de un run propio ---

def run_sources(session: Session, run: Run) -> list[dict] | None:
    """Las fuentes de un run con nombres: por cada red, qué foros entraron y
    cuántos tiene. None si el run no filtra por foro (entraron todos).

    `[{"name_sm", "forums": [name_f, ...], "total"}, ...]`, con todas las redes
    que tienen foros, también las que quedaron afuera enteras: que una red no
    entró es parte de lo que hay que poder leer.

    Va en la ficha porque `params_r["foros"]` son `id_f`, que en la base de
    quien la importa no significan nada.
    """
    foros = run_forum_filter(run)["foros"]
    if foros is None:
        return None
    incluidos = set(foros)
    filas = (
        session.query(SocialMedia.id_sm, SocialMedia.name_sm, Forum.id_f, Forum.name_f)
        .join(Forum, Forum.id_sm == SocialMedia.id_sm)
        .order_by(SocialMedia.name_sm, Forum.name_f)
        .all()
    )
    redes: dict[int, dict] = {}
    for id_sm, name_sm, id_f, name_f in filas:
        red = redes.setdefault(id_sm, {"name_sm": name_sm, "forums": [], "total": 0})
        red["total"] += 1
        if id_f in incluidos:
            red["forums"].append(name_f)
    return list(redes.values())


def _run_setup(session: Session, run: Run) -> dict:
    """Con qué se corrió un run: sus datos, sus fuentes, su snapshot y su
    pipeline."""
    snapshot = run.snapshot_1
    pipeline, steps = obtener_pipeline_con_pasos(session, run.id_pp)
    return {
        "run": {
            "id_r": run.id_r,
            "date_r": _iso(run.date_r),
            "desc_r": run.desc_r,
            "is_training_r": bool(run.is_training_r),
            "topic_qtty_r": run.topic_qtty_r,
            "params_r": run.params_r,
        },
        # None: no se filtró por foro.
        "sources": run_sources(session, run),
        # None: el run corrió contra todo lo que había en la base.
        "snapshot": snapshot and {
            "name_ss": snapshot.name_ss,
            "desc_ss": snapshot.desc_ss,
            "max_id_m_ss": snapshot.max_id_m_ss,
            "msg_qtty_ss": snapshot.msg_qtty_ss,
            "date_ss": _iso(snapshot.date_ss),
        },
        "pipeline": {
            "name_pp": pipeline.name_pp,
            "desc_pp": pipeline.desc_pp,
            "steps": [
                {"order_ps": s.order_ps, "name_p": s.name_p,
                 "version_p": s.version_p, "params_p": s.params_p}
                for s in steps
            ],
        },
    }


def run_ficha(session: Session, id_r: int) -> dict:
    """La ficha de un run de modelo terminado, lista para pasarle a otro.

    Lleva sus propios tópicos porque los resultados los nombran por `id_dt`
    (las claves de `per_topic`, y a veces dentro de `detail`), y esos ids sólo
    existen en esta base. Los `results_ev` viajan sin tocar.

    Sólo entran las evaluaciones terminadas y sin error; el resto se lista en
    `skipped_evaluations`. Si el run es de inferencia, `training_run` dice con
    qué se entrenó la instancia.

    El autor es el del run; si no tiene (los anteriores a que se registrara),
    el `USUARIO` del .env de quien exporta.

    LookupError si el run no existe, ValueError si no se puede exportar.
    """
    run = obtener_run(session, id_r)
    if run is None:
        raise LookupError(f"Run {id_r} no encontrado")
    if run.id_mi is None or run.status_r != FINISHED:
        raise ValueError("Sólo se exporta la ficha de un run de modelo en estado FINISHED")
    if run.date_r is None:
        raise ValueError(f"El run {id_r} no tiene fecha (`date_r`), que es parte de su identidad al importarlo")

    author = run.user_1.name_u if run.user_1 else local_user_name()
    if author is None:
        raise ValueError(
            f"El run {id_r} no tiene autor y no hay `USUARIO` en el .env: "
            "configuralo para poder exportar"
        )

    evaluations, skipped = [], []
    for ev in list_evaluations(session, id_r):
        name_em = ev.evaluation_method_1.name_em
        if ev.status_ev == FINISHED and ev.results_ev and "error" not in ev.results_ev:
            evaluations.append({"name_em": name_em, "results_ev": ev.results_ev})
        else:
            skipped.append({"name_em": name_em, "status_ev": ev.status_ev})
    if not evaluations:
        raise ValueError(f"El run {id_r} no tiene ninguna evaluación terminada para exportar")

    instance = run.model_instance_1
    model = instance.model_1
    training = instance.training_run_1
    topics = (
        session.query(DynamicTopic)
        .filter(DynamicTopic.id_r == id_r)
        .order_by(DynamicTopic.topic_idx_dt)
        .all()
    )

    return {
        "version": FICHA_VERSION,
        "author": author,
        "exported": datetime.now().astimezone().isoformat(timespec="seconds"),
        **_run_setup(session, run),
        "model": {
            "name_mdl": model.name_mdl,
            "desc_mdl": model.desc_mdl,
            "trainable_mdl": bool(model.trainable_mdl),
            "params_mdl": model.params_mdl,
        },
        "model_instance": {
            "name_mi": instance.name_mi,
            "params_mi": instance.params_mi,
        },
        "training_run": (
            _run_setup(session, training)
            if training is not None and training.id_r != run.id_r else None
        ),
        "topics": [
            {"id_dt": t.id_dt, "topic_idx_dt": t.topic_idx_dt, "name_dt": t.name_dt,
             "description_dt": t.description_dt,
             "keywords_dt": t.keywords_dt, "is_outlier_dt": bool(t.is_outlier_dt)}
            for t in topics
        ],
        "evaluations": evaluations,
        "skipped_evaluations": skipped,
    }


# --- Lectura: runs importados ---

def list_imported_runs(session: Session):
    """Los runs importados, del más nuevo al más viejo. Sin la ficha: pesa
    decenas de KB por fila y el listado no la usa."""
    return (
        session.query(ImportedRun)
        .options(defer(ImportedRun.ficha_ir))
        .order_by(ImportedRun.id_ir.desc())
        .all()
    )


def get_imported_run(session: Session, id_ir: int):
    """Un run importado, con su ficha. Devuelve None si no existe."""
    return session.get(ImportedRun, id_ir)


# --- Creación ---

def _validate_ficha(ficha) -> datetime:
    """Revisa lo mínimo que hace falta para guardar y mostrar una ficha, y
    devuelve la fecha del run original. El resto de la metadata es libre."""
    if not isinstance(ficha, dict):
        raise ValueError("La ficha no es un objeto JSON")
    if ficha.get("version") != FICHA_VERSION:
        raise ValueError(
            f"Versión de ficha {ficha.get('version')!r} no soportada "
            f"(esta base lee la {FICHA_VERSION})"
        )

    author = ficha.get("author")
    limit = ImportedRun.author_ir.type.length
    if not isinstance(author, str) or not 0 < len(author.strip()) <= limit:
        raise ValueError(f"La ficha no trae un autor válido (`author`, hasta {limit} caracteres)")

    run = ficha.get("run")
    # `bool` es subclase de `int`: un `true` pasaría por id.
    if not isinstance(run, dict) or type(run.get("id_r")) is not int:
        raise ValueError("La ficha no trae el run de origen (`run.id_r`)")
    try:
        origin_date = datetime.fromisoformat(run.get("date_r"))
    except (TypeError, ValueError):
        raise ValueError("La ficha no trae una fecha de run válida (`run.date_r`)") from None
    if origin_date.tzinfo is not None:
        origin_date = origin_date.astimezone().replace(tzinfo=None)

    evaluations = ficha.get("evaluations")
    if not isinstance(evaluations, list) or not evaluations:
        raise ValueError("La ficha no trae evaluaciones (`evaluations`)")
    for ev in evaluations:
        if (not isinstance(ev, dict) or not isinstance(ev.get("name_em"), str)
                or not isinstance(ev.get("results_ev"), dict)):
            raise ValueError("Cada evaluación de la ficha tiene que traer `name_em` y `results_ev`")
    return origin_date


def _snapshot_warnings(session: Session, snapshot) -> list[str]:
    """Si el corpus del run importado es el de esta base. Compara por nombre y
    cantidad de mensajes, no por `id_ss` ni `max_id_m_ss`: dos bases pueden
    haber numerado distinto el mismo corte."""
    if not isinstance(snapshot, dict) or not snapshot.get("name_ss"):
        return ["El run se corrió sin snapshot: no hay forma de saber si su corpus es el mismo que el tuyo."]

    name_ss, msg_qtty_ss = snapshot["name_ss"], snapshot.get("msg_qtty_ss")
    local = session.query(Snapshot).filter(Snapshot.name_ss == name_ss).all()
    if not local:
        return [
            f"No tenés un snapshot llamado '{name_ss}': las métricas de este run "
            "no son comparables con las de los tuyos."
        ]
    if not any(s.msg_qtty_ss == msg_qtty_ss for s in local):
        return [
            f"Tu snapshot '{name_ss}' tiene {local[0].msg_qtty_ss} mensajes y el del "
            f"run importado {msg_qtty_ss}: no es el mismo corpus."
        ]
    return []


def import_run_ficha(session: Session, ficha: dict) -> tuple[ImportedRun, bool, list[str]]:
    """Guarda la ficha de un run de otra base. No hace commit.

    Devuelve la fila, si se creó (False: ya estaba y se pisó) y los avisos
    sobre el snapshot, que informan pero no impiden importar.

    La identidad es (autor, `id_r` de origen, fecha del run): reimportar la
    misma ficha, o una más nueva del mismo run, actualiza la fila.

    ValueError si la ficha está mal formada. FichaConflict si es de un run de
    esta misma base, y MissingMethods si trae métodos que no están en
    `evaluation_method`: se rechaza entera, hasta que el catálogo esté al día.
    """
    origin_date = _validate_ficha(ficha)
    author = ficha["author"].strip()
    origin_id_r = ficha["run"]["id_r"]

    known = {m.name_em for m in list_evaluation_methods(session)}
    missing = sorted({ev["name_em"] for ev in ficha["evaluations"]} - known)
    if missing:
        raise MissingMethods(
            "A tu catálogo `evaluation_method` le faltan métodos que trae la ficha: "
            f"{', '.join(missing)}. Dalos de alta (ver el README de lib/evaluation) "
            "y volvé a importar."
        )

    own = session.get(Run, origin_id_r)
    if own is not None and own.date_r == origin_date:
        raise FichaConflict(
            f"La ficha es del run {origin_id_r} de esta misma base: ya lo tenés, no se importa"
        )

    row = (
        session.query(ImportedRun)
        .filter(
            ImportedRun.author_ir == author,
            ImportedRun.origin_id_r_ir == origin_id_r,
            ImportedRun.origin_date_ir == origin_date,
        )
        .one_or_none()
    )
    created = row is None
    if created:
        row = ImportedRun(author_ir=author, origin_id_r_ir=origin_id_r, origin_date_ir=origin_date)
        session.add(row)

    model = ficha.get("model")
    name_mdl = model.get("name_mdl") if isinstance(model, dict) else None
    desc_r = ficha["run"].get("desc_r")
    row.model_ir = name_mdl[:ImportedRun.model_ir.type.length] if isinstance(name_mdl, str) else None
    row.desc_ir = desc_r[:ImportedRun.desc_ir.type.length] if isinstance(desc_r, str) else None
    row.date_ir = func.now()  # el reloj de la base, no el del contenedor
    row.ficha_ir = ficha
    session.flush()  # id_ir queda disponible sin commit
    return row, created, _snapshot_warnings(session, ficha.get("snapshot"))


# --- Borrado ---

def delete_imported_run(session: Session, id_ir: int) -> None:
    """Borra un run importado. No hace commit. Es una copia: el original sigue
    en la base de su autor y se puede volver a importar.

    LookupError si no existe.
    """
    row = session.get(ImportedRun, id_ir)
    if row is None:
        raise LookupError(f"Run importado {id_ir} no encontrado")
    session.delete(row)
    session.flush()
