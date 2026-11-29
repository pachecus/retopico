"""
Funciones de acceso a datos (capa "CRUD").

Estas son las funciones que, más adelante, los endpoints de la API van
a llamar. Por ahora se pueden probar directo desde una consola Python
o un script, sin necesidad de tener el servidor HTTP corriendo.

Convención: cada función recibe una `session` ya abierta (no la crea
ni la cierra ella misma) para que quien la llama controle el ciclo de
vida de la transacción (commit/rollback) según el caso de uso.

Organización del paquete: un módulo por tabla o por tema (ver la lista de
imports de abajo, que sigue el orden del modelo de datos). Dentro de cada
módulo van primero las funciones de lectura (listar/obtener/buscar/contar),
después las de creación, después las de modificación y por último las de
borrado. Los helpers privados (prefijo `_`) se ubican justo antes de la
primera función pública que los usa.

Todo se sigue pidiendo como `crud.<nombre>`: este archivo re-exporta cada
nombre de cada módulo, privados incluidos, y lo que el `crud.py` original
importaba de otro lado (`crud.random`, los modelos).

Nota de arquitectura: las funciones de orquestación (reset de
schedules, cola de runs, diagnóstico) viven acá y no en `orchestrators/`
porque nadie toca MariaDB salvo `db_manager`. Constantes como la hora
de reset o el máximo de ejecución llegan como parámetro, y sus valores
por defecto viven acá y no en el orquestador: la API también los
necesita para validar, y no puede importar un orquestador.
"""

import os
import random
import re
from bisect import bisect_right
from collections import Counter
from datetime import date, datetime, time, timedelta
from typing import NamedTuple

from sqlalchemy import case, cast, func, insert, or_, select, text, update
from sqlalchemy.dialects.mysql import DOUBLE as MYSQL_DOUBLE
from sqlalchemy.dialects.mysql import insert as mysql_insert
from sqlalchemy.orm import Session, defer, joinedload

from ..models import (
    Config, SocialMedia, Forum, Thread, Message, DynamicTopic,
    MessageVersion, MessageTopic, ThreadTopic, Schedule, Preprocessing,
    PipelineSequence, PreprocessingPipeline, Snapshot, Run, Model,
    ModelInstance, Evaluation, EvaluationMethod, User, ImportedRun,
)

from .corpus import upsert_filas, mensajes_hasta, snapshots_hasta, verificar_snapshot
from .redes import listar_social_media, cambiar_estado_social_media
from .foros import (
    listar_foros, foros_con_estado, foros_a_recorrer, cobertura_de_la_ventana,
    crear_foro, renombrar_foro, actualizar_identificador, marcar_foro_completo,
    borrar_foro,
)
from .hilos import (
    listar_threads_de_foro, hilos_del_foro, _hilos_a_refrescar, hilos_a_refrescar,
    contar_hilos_a_refrescar, rango_recolectado, crear_thread, crear_hilo,
    marcar_hilo_completo, marcar_hilo_incompleto,
)
from .mensajes_lectura import (
    _ultima_version_limpia, listar_mensajes_de_thread, buscar_en_mensajes,
    total_mensajes, mensajes_existentes, IDIOMA_SIN_DETECTAR, _filtrar_por_idioma,
    _filtrar_por_probabilidad, _filtrar_por_foros, foros_inexistentes,
    _query_mensajes_filtrados, contar_mensajes_filtrados, CANDIDATOS_POR_MENSAJE,
    _techo_de_ids, _elegir_ids_al_azar, muestrear_mensajes, mapa_contexto_threads,
    exportar_mensajes_filtrados,
)
from .mensajes_estadisticas import (
    _conteo_mensajes_por_thread, _conteo_mensajes_por_thread_y_anio,
    estadisticas_mensajes_por_anio, estadisticas_mensajes_por_red_social,
    estadisticas_mensajes_por_foro, _codigos_de_idioma,
    _conteo_mensajes_por_thread_e_idioma, estadisticas_mensajes_por_idioma,
    listar_idiomas_detectados, BINS_PROBABILIDAD, TRAMO_SIN_PROBABILIDAD,
    _tramo_probabilidad, distribucion_probabilidad_idioma,
)
from .mensajes_escritura import (
    crear_mensaje, _BASE64, _IMAGEN_INCRUSTADA, MARCADOR_IMAGEN, MAX_BYTES_MENSAJE,
    _SUFIJO_RECORTE, limpiar_mensaje, _idioma_de, _entrantes, insertar_mensajes,
    FRENO_FRACCION, FRENO_MINIMO, Reconciliacion, _frena, reconciliar_mensajes,
    borrar_mensajes, mensajes_sin_idioma, contar_mensajes_sin_idioma,
    _FILAS_POR_UPDATE, guardar_idiomas,
)
from .alcance import AlcanceDeRun
from .versiones import (
    run_language_filters, _filter_by_run_language, run_forum_filter,
    _filter_by_run_forums, mensajes_para_run, mensajes_limpios_para_run,
    cobertura_preprocesamiento, contar_ids_en_alcance, preprocessing_coverage,
    _query_mensajes_procesados, contar_mensajes_procesados,
    _elegir_ids_procesados_al_azar, muestrear_comparacion_mensajes,
    guardar_versiones_mensajes,
)
from .resultados import (
    guardar_topicos, hilos_de_mensajes, guardar_asignaciones_mensajes,
    guardar_asignaciones_hilos, guardar_resultado_modelo, contar_topicos_de_run,
)
from .config import (
    _OFFSET_UY, _valor_config, ventana_del_corpus, ventana_cambiada_en,
    config_de_recoleccion, _mensaje_de_ventana, avanzar_ventana,
)
from .snapshots import listar_snapshots, crear_snapshot
from .preprocesamiento import (
    listar_modulos_preprocesamiento, obtener_modulo_preprocesamiento,
    crear_modulo_preprocesamiento, actualizar_modulo_preprocesamiento,
    eliminar_modulo_preprocesamiento,
)
from .pipelines import (
    listar_pipelines, listar_pipelines_combo, obtener_pipeline_con_pasos,
    crear_pipeline, actualizar_pipeline, reemplazar_secuencia_pipeline,
    eliminar_pipeline,
)
from .schedules import (
    HORA_RESET, MAX_EXECUTION_TIME, _UN_DIA, _desde_medianoche,
    ultima_ventana_valida, validar_ventana, listar_schedules, obtener_schedule,
    schedules_colgados, hay_schedules_en_error, proximo_schedule, solapamientos,
    crear_schedule, actualizar_schedule, detener_todo, reactivar_todos, _como_time,
    _ultimo_borde, resetear_schedules, iniciar_schedule, cerrar_schedule,
    borrar_schedule,
)
from .usuarios import local_user_name, get_or_create_user
from .modelos import listar_modelos, obtener_modelo, crear_modelo, actualizar_modelo, eliminar_modelo
from .instancias import (
    listar_model_instances, obtener_model_instance, model_instances_por_nombre,
    crear_model_instance, modificar_model_instance, borrar_model_instance,
)
from .runs import (
    _run_con_nombres, listar_runs, obtener_run, es_run_de_cluster, proximo_run,
    crear_run, recuperar_runs_colgados, iniciar_run, registrar_ejecucion_cluster,
    reintentar_run, interrupt_run, delete_run, cerrar_run,
)
from .topicos import (
    topics_of_run, topic_assignments, contar_asignaciones, _message_counts_by_thread_and_topic,
    topic_counts_by_source, topic_counts_by_day, topic_messages,
)
# El cálculo vive afuera de `crud` (usa numpy); acá queda el nombre de siempre.
from ..hilos_compartidos import topic_shared_threads
from .evaluaciones import (
    list_evaluation_methods, get_evaluation_method, list_evaluations,
    list_all_evaluations, list_all_evaluations_global, next_evaluation, enqueue_evaluation,
    enqueue_run_evaluations, recover_hung_evaluations, start_evaluation,
    close_evaluation,
)
from .fichas import (
    FICHA_VERSION, FichaConflict, MissingMethods, _iso, run_sources, _run_setup,
    run_ficha, list_imported_runs, get_imported_run, _validate_ficha,
    _snapshot_warnings, import_run_ficha, delete_imported_run,
)
from .resumenes import contar_registros, diagnostico
