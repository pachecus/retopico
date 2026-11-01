"""Componente compartido de tareas.

- `prefill_task`: abrir "Encolar tarea" con valores ya cargados. Lo usan la
  cola de Tareas ("Duplicar") y el muestreo de Mensajes ("Crear tarea con
  estos filtros"). El contrato entre páginas son las dos claves de
  `session_state` de acá; quien las consume es `apply_prefill` en Tareas.
- `render_progress`: la barra de un run que está corriendo, en la cola de
  Tareas y en el dashboard.
"""

import streamlit as st

from components.api import fetch_silencioso
from components.ui import numero


def prefill_task(**values) -> None:
    """Deja valores para el formulario de "Encolar" y pide saltar a esa pestaña.

    Se guardan aparte y no directo en las `key` de los widgets: Streamlit no
    deja escribir el estado de un widget que ya se dibujó en esta corrida, y
    desde la cola el formulario ya está dibujado. Tareas los aplica antes de
    dibujarlo.

    Claves que entiende: las mismas de `params_r` (`fecha_inicio`,
    `fecha_fin`, `idiomas`, `prob_min`, `prob_max`, `foros`, `cluster`) más `id_ss`,
    `id_pp`, `id_mi` y `desc_r`. Lo que no venga queda en su default.
    """
    st.session_state["_task_prefill"] = values
    st.session_state["_jump_to_encolar"] = True


def _duration(secs: float) -> str:
    """`42 s`, `17 min`, `3 h 10 min`: lo que se lee de un vistazo."""
    secs = int(secs)
    if secs < 60:
        return f"{secs} s"
    if secs < 3600:
        return f"{secs // 60} min"
    return f"{secs // 3600} h {secs % 3600 // 60} min"


def render_progress(id_r: int) -> None:
    """Barra de avance de un run en RUNNING, armada con `/runs/{id}/progress`.

    El restante es el de la fase actual: un run de modelo pasa por varias y
    no todas se pueden medir (el Gibbs de BTM, la consolidación del LLM), así
    que no hay un total del run entero que no sea inventado.
    """
    progress, err = fetch_silencioso(f"/runs/{id_r}/progress")
    if err:
        st.caption(f"No se pudo leer el progreso: {err}")
        return
    if not progress or not progress.get("phase") or progress.get("finished"):
        return

    text = f"**{progress['phase']}**"
    if progress.get("done") is not None:
        of_total = f" de {numero(progress['total'])}" if progress.get("total") else ""
        text += f" · {numero(progress['done'])}{of_total} {progress.get('unit') or ''}"
    if progress.get("eta_secs") is not None:
        text += f" · ~{_duration(progress['eta_secs'])} restantes de esta fase"
    elif progress.get("phase_elapsed_secs") is not None:
        text += f" · en esta fase hace {_duration(progress['phase_elapsed_secs'])}"
    if progress.get("elapsed_secs") is not None:
        text += f" · total {_duration(progress['elapsed_secs'])}"

    if progress.get("fraction") is not None:
        st.progress(progress["fraction"], text=text)
    else:
        st.caption(f":material/hourglass_empty: {text}")
