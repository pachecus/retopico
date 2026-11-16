"""Cómo se arma la respuesta de un run, y dónde están los modelos entrenados."""

import os
from pathlib import Path
from typing import Optional

from lib.db_manager import crud


# La carpeta modelos/ del orquestador (ver docker-compose.yml).
MODELOS_DIR = Path(os.getenv("MODELOS_DIR", "/modelos"))


def _modelo_en_pc(id_mi: int) -> Optional[Path]:
    """El modelo entrenado de la instancia en esta PC: `modelo_{id_mi}.pkl`, o una
    carpeta en BERTopic y el ETM. Se prueban las dos porque esta imagen no tiene
    las dependencias de los modelos para preguntarle la extensión a la clase."""
    for ruta in (MODELOS_DIR / f"modelo_{id_mi}.pkl", MODELOS_DIR / f"modelo_{id_mi}"):
        if ruta.exists():
            return ruta
    return None


def _archivo_modelo_en_pc(id_mi: Optional[int]) -> Optional[str]:
    """Con qué nombre se baja (una carpeta va comprimida); None si no está."""
    ruta = _modelo_en_pc(id_mi) if id_mi is not None else None
    if ruta is None:
        return None
    return ruta.name if ruta.is_file() else f"{ruta.name}.zip"


def _entrenamiento_de_inferencia(run, mi) -> dict:
    """Qué corrida entrenó la instancia y si fue en el cluster; None si no es inferencia."""
    entrenamiento = mi.training_run_1 if mi is not None and not run.is_training_r else None
    return {
        "run_entrenamiento": entrenamiento.id_r if entrenamiento else None,
        "entrenamiento_en_cluster": crud.es_run_de_cluster(entrenamiento) if entrenamiento else None,
    }


def _run_a_dict(run) -> dict:
    """Una corrida como la ve el frontend: ids para los combos, nombres para
    mostrar. Un `id_pp: 1` no le dice nada a nadie."""
    mi = run.model_instance_1  # None si es un run de solo preprocesamiento
    return {
        "id_r": run.id_r,
        "id_pp": run.id_pp,
        "id_mi": run.id_mi,
        "id_ss": run.id_ss,
        "id_u": run.id_u,
        "pipeline": run.preprocessing_pipeline_1.name_pp if run.preprocessing_pipeline_1 else None,
        # Nombre del modelo base, accedido a través de la instancia
        "modelo": mi.model_1.name_mdl if mi and mi.model_1 else None,
        "instancia": mi.name_mi if mi else None,
        "snapshot": run.snapshot_1.name_ss if run.snapshot_1 else None,
        "usuario": run.user_1.name_u if run.user_1 else None,
        "date_r": run.date_r,
        "desc_r": run.desc_r,
        "topic_qtty_r": run.topic_qtty_r,
        "params_r": run.params_r,
        "status_r": run.status_r,
        "is_training_r": run.is_training_r,
        **_entrenamiento_de_inferencia(run, mi),
        "modelo_en_pc": _archivo_modelo_en_pc(run.id_mi),
        # Implícito: sin instancia, es sólo preprocesamiento.
        "tipo": "preprocesamiento" if run.id_mi is None else "modelo",
    }
