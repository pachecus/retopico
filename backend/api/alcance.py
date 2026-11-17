"""Qué mensajes le tocan a un run: sus fechas, su cobertura y el CSV que los exporta."""

import csv
import io
from datetime import date
from typing import Optional

from sqlalchemy.orm import Session

from lib.db_manager import crud
from lib.dominio import params_run
from lib.db_manager.database import get_session


def _generar_csv_mensajes(
    fecha_inicio=None,
    fecha_fin=None,
    id_sm=None,
    id_ss=None,
    idiomas=None,
    prob_min=None,
    prob_max=None,
    foros=None,
):
    """
    Generador compartido por `/mensajes/exportar` y
    `/runs/{id_r}/exportar/csv`: arma el CSV del universo COMPLETO de
    mensajes que cumplen el filtro dado, en streaming.

    La Query se arma en `crud` sin materializar y se recorre con
    `.yield_per()`, escribiendo cada fila al vuelo. Así el proceso no
    necesita cargar en memoria un corpus que puede tener millones de filas
    antes de poder empezar a responder.

    Abre su propia sesión de DB (no usa `Depends(get_db)`, que la cerraría
    apenas termina la función que llama a este generador, antes de que
    Starlette empiece a consumirlo) y la cierra explícitamente al final.
    """
    session = next(get_session())
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    try:
        # Se resuelve una sola vez, no por mensaje: mucho más chico que
        # `messages`, así que evita el JOIN fila por fila (ver docstring
        # de `exportar_mensajes_filtrados`).
        contexto = crud.mapa_contexto_threads(session)

        writer.writerow(["id_m", "red_social", "foro", "thread", "fecha", "mensaje", "id_t"])
        yield buffer.getvalue()
        buffer.seek(0)
        buffer.truncate(0)

        query = crud.exportar_mensajes_filtrados(
            session, fecha_inicio, fecha_fin, id_sm, id_ss, idiomas, prob_min, prob_max,
            foros=foros,
        )
        # `stream_results=True` le pide al driver (pymysql) un cursor
        # server-side: sin esto, `.yield_per()` no sirve de mucho porque
        # el driver ya bajó el resultset completo a memoria antes de que
        # este loop arranque a iterar.
        query = query.execution_options(stream_results=True)

        filas_en_buffer = 0
        for fila in query.yield_per(2000):
            thread, foro, red_social = contexto.get(fila.id_t, ("", "", ""))
            writer.writerow([fila.id_m, red_social, foro, thread, fila.date_m, fila.message_m, fila.id_t])
            filas_en_buffer += 1
            # Se junta un lote de filas antes de flushear la respuesta:
            # emitir un chunk HTTP por fila desperdicia I/O de red.
            if filas_en_buffer >= 500:
                yield buffer.getvalue()
                buffer.seek(0)
                buffer.truncate(0)
                filas_en_buffer = 0

        if filas_en_buffer:
            yield buffer.getvalue()
    finally:
        session.close()


def _fechas_de_run(run) -> tuple[Optional[date], Optional[date]]:
    """Rango de fechas de un run, leído de `params_r` con las mismas claves
    que ya entiende `crud.mensajes_para_run` ('fecha_inicio' / 'fecha_fin',
    string ISO 'YYYY-MM-DD'). Ninguna de las dos es obligatoria."""
    params = params_run.params_de(run)
    inicio, fin = params_run.fecha_inicio(params), params_run.fecha_fin(params)
    fecha_inicio = date.fromisoformat(inicio) if inicio else None
    fecha_fin = date.fromisoformat(fin) if fin else None
    return fecha_inicio, fecha_fin


def _cobertura_de_run(db: Session, run) -> dict:
    """Cuántos mensajes de la corrida ya están preprocesados con su pipeline.
    `completo` exige al menos uno: si no, iría al cluster un modelo sin textos."""
    fecha_inicio, fecha_fin = _fechas_de_run(run)
    cobertura = crud.cobertura_preprocesamiento(
        db, run.id_pp, run.id_ss, fecha_inicio, fecha_fin,
        **crud.run_language_filters(run),
        **crud.run_forum_filter(run),
    )
    total, ya_procesados = cobertura["total"], cobertura["ya_procesados"]
    return {
        "total": total,
        "ya_procesados": ya_procesados,
        "faltan": total - ya_procesados,
        "completo": total > 0 and ya_procesados == total,
    }
