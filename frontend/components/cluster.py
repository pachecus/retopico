"""
Componente: los comandos para correr una tarea en ClusterUY, armados para esa
tarea y para quien usa este frontend, listos para copiar y pegar. El recorrido
completo está en backend/orchestrators/cluster/README.md.

El usuario y la carpeta de descargas salen del .env (CLUSTER_USUARIO y
CLUSTER_CARPETA_LOCAL, ver .env.example) porque son de cada uno. El host, el
puerto y las rutas del cluster son los mismos para todos.
"""

import os
from dataclasses import dataclass

import streamlit as st

from components.api import fetch

HOST_SSH = "login.cluster.uy"
# El scp entra por otro host y otro puerto que el ssh: así lo pide el cluster.
HOST_SCP = "cluster.uy"
PUERTO_SCP = 10022
# Las rutas del estándar (ver el README de processing_standalone): relativas al
# HOME, que es donde arranca scp del lado del cluster.
REMOTO_INPUT = "proyect/input/"
REMOTO_OUTPUT = "proyect/output/"
LANZAR = "~/proyect/uy-social-topic-modeling/backend/orchestrators/cluster/lanzar.sh"

EN_PC = ":green-background[en tu PC]"
EN_CLUSTER = ":orange-background[en el cluster]"


@dataclass
class Paso:
    titulo: str
    donde: str | None = None  # EN_PC, EN_CLUSTER o None si no es un comando
    comando: str | None = None
    lenguaje: str = "bash"
    nota: str | None = None


def usuario_cluster() -> str:
    return os.getenv("CLUSTER_USUARIO", "").strip()


def carpeta_local() -> str:
    # Sin la barra final: en PowerShell, `"E:\\Descargas\\"` escapa la comilla de
    # cierre al pasarle el argumento a scp.
    return os.getenv("CLUSTER_CARPETA_LOCAL", "").strip().rstrip("\\/")


def _local(carpeta: str, archivo: str | None = None) -> str:
    """Una ruta de tu PC para scp. Entre comillas, por si la carpeta tiene
    espacios. Sin carpeta configurada, el archivo a secas (o `.` como destino):
    el comando se corre parado en la carpeta de descargas."""
    if not carpeta:
        return archivo or "."
    return f'"{carpeta}\\{archivo}"' if archivo else f'"{carpeta}"'


def armar_pasos(id_r: int, es_modelo: bool, preprocesa: bool, usuario: str, carpeta: str,
                entrenamiento: int | None = None) -> list[Paso]:
    """Los pasos para correr la tarea en el cluster.

    `preprocesa` dice si el cluster tiene que preprocesar (la base no tiene
    todo preprocesado): ahí va el CSV de mensajes crudos y vuelve el procesado.
    Si no, va el de textos limpios y corre solo el modelo. El que decide qué
    jobs lanzar es `lanzar.sh`, mirando la configuración; estos pasos solo
    tienen que mandarle los archivos que corresponden y traer los que deja.

    `entrenamiento` es la tarea que entrenó la instancia, si esta es una
    inferencia: su modelo tiene que seguir en el cluster.
    """
    csv = f"run_{id_r}_mensajes.csv" if preprocesa else f"run_{id_r}_textos.csv"
    config = f"run_{id_r}_config.yaml"
    boton_csv = "Preparar CSV" if preprocesa else "Preparar textos procesados"
    destino = f"{usuario}@{HOST_SCP}"

    if preprocesa and es_modelo:
        que_lanza = (
            "Lanza dos jobs: el preprocesamiento y el modelo, que espera y arranca "
            "solo cuando el primero termina bien."
        )
    elif preprocesa:
        que_lanza = "Lanza el job de preprocesamiento."
    else:
        que_lanza = "Lanza el job del modelo."
    if entrenamiento is not None:
        que_lanza += (
            f" Infiere con el modelo que entrenó la tarea #{entrenamiento}: lo busca en "
            f"`~/proyect/output/run_{entrenamiento}_modelo/`."
        )

    salidas = []
    if preprocesa:
        salidas.append(f"run_{id_r}_procesado.csv")
    if es_modelo:
        salidas.append(f"run_{id_r}_modelo.zip")

    pasos = [
        Paso(
            "Bajá los archivos de la tarea",
            nota=(
                f"Con **{boton_csv}** y **Preparar YAML**, acá arriba: `{csv}` y `{config}`. "
                "Si ya tenías alguno con el mismo nombre en la carpeta, borralo antes: el "
                "navegador guardaría el nuevo como `(1)` y los comandos subirían el viejo."
            ),
        ),
        Paso(
            "Subí el CSV al cluster", EN_PC,
            f"scp -P {PUERTO_SCP} {_local(carpeta, csv)} {destino}:{REMOTO_INPUT}",
            "powershell", "Te pide la contraseña.",
        ),
        Paso(
            "Subí la configuración", EN_PC,
            f"scp -P {PUERTO_SCP} {_local(carpeta, config)} {destino}:{REMOTO_INPUT}",
            "powershell", "Te pide la contraseña de nuevo.",
        ),
        Paso("Entrá al cluster", EN_PC, f"ssh {usuario}@{HOST_SSH}", "powershell"),
        Paso(
            "Lanzá la corrida", EN_CLUSTER, f"bash {LANZAR} {id_r}",
            nota=f"{que_lanza} Si te falta un archivo, avisa cuál antes de mandar nada.",
        ),
        Paso(
            "Mirá cómo va", EN_CLUSTER,
            f'squeue -u {usuario} -o "%.10i %.15j %.3t %.10M %R"',
            nota=(
                "`R` es corriendo y `PD` es en espera; un modelo en `PD` con `(Dependency)` "
                "espera al preprocesamiento. Cuando la tarea no aparece más, terminó: los "
                "logs quedan en `~/proyect/logs`."
            ),
        ),
        Paso(
            "Bajá los resultados", EN_PC,
            "\n".join(
                f"scp -P {PUERTO_SCP} {destino}:{REMOTO_OUTPUT}{salida} {_local(carpeta)}"
                for salida in salidas
            ),
            "powershell",
            "Uno por archivo: te pide la contraseña en cada uno.",
        ),
    ]

    importar = []
    if preprocesa:
        importar.append(f"`run_{id_r}_procesado.csv` en **CSV procesado**")
    if es_modelo:
        importar.append(f"`run_{id_r}_modelo.zip` en **Resultado del modelo**")
    cierre = "El orden da igual: la tarea se cierra con el `.zip`." if preprocesa and es_modelo else ""
    pasos.append(Paso("Importalos", nota=f"Acá abajo: {' y '.join(importar)}. {cierre}".strip()))
    return pasos


def render_comandos(run: dict) -> None:
    """Panel de comandos para una tarea marcada para el cluster."""
    st.markdown("##### 🖥️ Comandos para correrla en el cluster")
    id_r = run["id_r"]
    es_modelo = run["tipo"] == "modelo"
    entrenamiento = run.get("run_entrenamiento")
    if entrenamiento is not None and not run.get("entrenamiento_en_cluster"):
        st.warning(
            f"Esta tarea infiere con el modelo que entrenó la tarea #{entrenamiento} en "
            "local: ese modelo no está en el cluster, así que no se puede correr allá."
        )
        return
    usuario = usuario_cluster()
    if not usuario:
        st.warning(
            "Para ver los comandos falta tu usuario del cluster: agregá "
            "`CLUSTER_USUARIO` (y si querés `CLUSTER_CARPETA_LOCAL`) a tu `.env` y "
            "recreá el frontend con `docker compose up -d frontend`. Ver `.env.example`."
        )
        return

    clave = f"cobertura_{id_r}"
    if st.button(
        "🔍 Armar comandos", key=f"armar_{id_r}",
        help=(
            "Revisa cuánto de la tarea ya está preprocesado en la base, para saber "
            "qué mandar al cluster. En rangos grandes tarda unos segundos."
        ),
    ):
        with st.spinner("Revisando el preprocesamiento..."):
            datos, err = fetch(f"/runs/{id_r}/cobertura", timeout=120)
        st.session_state[clave] = ("error", err) if err else ("ok", datos)

    estado = st.session_state.get(clave)
    if not estado:
        return
    tipo, datos = estado
    if tipo == "error":
        st.error(datos)
        return

    total, faltan = datos["total"], datos["faltan"]
    if total == 0:
        st.warning("La tarea no tiene mensajes en su rango: no hay nada para correr.")
        return
    preprocesa = not datos["completo"]
    if not preprocesa and not es_modelo:
        st.info(f"Los {total} mensajes de la tarea ya están preprocesados: no hay nada para correr en el cluster.")
        return
    if preprocesa:
        resumen = f"Faltan preprocesar {faltan} de {total} mensajes, así que el cluster preprocesa"
        resumen += " y después corre el modelo." if es_modelo else "."
    else:
        resumen = f"Los {total} mensajes ya están preprocesados en la base: en el cluster corre solo el modelo."
    st.caption(resumen)

    pasos = armar_pasos(id_r, es_modelo, preprocesa, usuario, carpeta_local(), entrenamiento)
    for numero, paso in enumerate(pasos, 1):
        st.markdown(f"**{numero}. {paso.titulo}**" + (f" &nbsp; {paso.donde}" if paso.donde else ""))
        if paso.comando:
            st.code(paso.comando, language=paso.lenguaje)
        if paso.nota:
            st.caption(paso.nota)

    if not carpeta_local():
        st.caption(
            "Los comandos de tu PC van sin ruta: corrélos parado en la carpeta donde bajaste "
            "los archivos, o configurá `CLUSTER_CARPETA_LOCAL` en tu `.env`."
        )
