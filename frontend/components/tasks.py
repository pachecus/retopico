"""Componente compartido: abrir "Encolar tarea" con values ya cargados.

Lo usan la cola de Tareas ("Duplicar") y el muestreo de Mensajes ("Crear
tarea con estos filtros"). El contrato entre páginas son las dos claves de
`session_state` de acá; quien las consume es `apply_prefill` en Tareas.
"""

import streamlit as st


def prefill_task(**values) -> None:
    """Deja values para el formulario de "Encolar" y pide saltar a esa pestaña.

    Se guardan aparte y no directo en las `key` de los widgets: Streamlit no
    deja escribir el estado de un widget que ya se dibujó en esta corrida, y
    desde la cola el formulario ya está dibujado. Tareas los aplica antes de
    dibujarlo.

    Claves que entiende: las mismas de `params_r` (`fecha_inicio`,
    `fecha_fin`, `idiomas`, `prob_min`, `prob_max`, `cluster`) más `id_ss`,
    `id_pp`, `id_mi` y `desc_r`. Lo que no venga queda en su default.
    """
    st.session_state["_task_prefill"] = values
    st.session_state["_jump_to_encolar"] = True
