"""
Componente: la sección "Correr en el cluster" de una tarea, como un solo
recorrido en orden. Bajar los archivos, los comandos para subirlos, lanzar y
traer los resultados, e importarlos, cada paso con su acción adentro. El
recorrido completo está en backend/orchestrators/cluster/README.md.

El usuario y la carpeta de descargas salen del .env (CLUSTER_USUARIO y
CLUSTER_CARPETA_LOCAL, ver .env.example) porque son de cada uno. El host, el
puerto y las rutas del cluster son los mismos para todos.
"""

import os
from dataclasses import dataclass, field

import streamlit as st

from components.api import API_PUBLICA, fetch, subir_archivo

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

# Etiqueta de estado de una tarea del cluster que espera su resultado. En la base
# está en INTERRUPTED (así el orquestador local no la toma y el import la acepta),
# pero en pantalla eso se lee como "se cortó".
ESTADO_EN_CLUSTER = "EN EL CLUSTER"


@dataclass
class Paso:
    titulo: str
    donde: str | None = None  # EN_PC, EN_CLUSTER o None si no es un comando
    comando: str | None = None
    lenguaje: str = "bash"
    nota: str | None = None
    # (nombre del archivo, endpoint de la API que lo exporta)
    descargas: list[tuple[str, str]] = field(default_factory=list)
    # (sufijo, etiqueta, extensión, endpoint de la API que lo importa, ayuda)
    importar: list[tuple[str, str, str, str, str]] = field(default_factory=list)


def espera_en_cluster(run: dict) -> bool:
    """Si la tarea es del cluster y está esperando que se importe su resultado."""
    return bool((run.get("params_r") or {}).get("cluster")) and run["status_r"] == "INTERRUPTED"


def usuario_cluster() -> str:
    return os.getenv("CLUSTER_USUARIO", "").strip()


def carpeta_local() -> str:
    # Sin la barra final: en PowerShell, una ruta entre comillas que termina en
    # barra escapa la comilla de cierre al pasarle el argumento a scp.
    return os.getenv("CLUSTER_CARPETA_LOCAL", "").strip().rstrip("\\/")


def _local(carpeta: str, archivo: str | None = None) -> str:
    """Una ruta de tu PC para scp. Entre comillas, por si la carpeta tiene
    espacios. Sin carpeta configurada, el archivo a secas (o `.` como destino):
    el comando se corre parado en la carpeta de descargas."""
    if not carpeta:
        return archivo or "."
    return f'"{carpeta}\\{archivo}"' if archivo else f'"{carpeta}"'


def armar_pasos(id_r: int, es_modelo: bool, preprocesa: bool, usuario: str, carpeta: str,
                entrenamiento: int | None = None, csv_importado: bool = False,
                modelo_a_subir: tuple[str, int] | None = None) -> list[Paso]:
    """Los pasos para correr la tarea en el cluster.

    `preprocesa` dice si el cluster tiene que preprocesar (la base no tiene
    todo preprocesado): ahí va el CSV de mensajes crudos y vuelve el procesado.
    Si no, va el de textos limpios y corre solo el modelo. El que decide qué
    jobs lanzar es `lanzar.sh`, mirando la configuración; estos pasos solo
    tienen que mandarle los archivos que corresponden y traer los que deja.

    `entrenamiento` es la tarea que entrenó la instancia, si esta es una
    inferencia. Si se entrenó en el cluster, su modelo sigue allá; si se entrenó
    en esta PC, `modelo_a_subir` es `(archivo, id_mi)`: el modelo se baja con los
    otros archivos y se sube a input/, donde lo busca `lanzar.sh`.
    `csv_importado` saca del último paso el CSV procesado que ya se importó.
    """
    if preprocesa:
        csv, endpoint_csv = f"run_{id_r}_mensajes.csv", f"/runs/{id_r}/exportar/csv"
    else:
        csv, endpoint_csv = f"run_{id_r}_textos.csv", f"/runs/{id_r}/exportar/textos"
    config = f"run_{id_r}_config.yaml"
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
    if modelo_a_subir is not None:
        que_lanza += (
            f" Infiere con el modelo que entrenó la tarea #{entrenamiento} en tu PC, "
            "el que subiste recién."
        )
    elif entrenamiento is not None:
        que_lanza += (
            f" Infiere con el modelo que entrenó la tarea #{entrenamiento}: lo busca en "
            f"`~/proyect/output/run_{entrenamiento}_modelo/`."
        )

    salidas = []
    if preprocesa:
        salidas.append(f"run_{id_r}_procesado.csv")
    if es_modelo:
        salidas.append(f"run_{id_r}_modelo.zip")

    importar = []
    if preprocesa and not csv_importado:
        importar.append((
            "csv", f"run_{id_r}_procesado.csv", "csv", f"/runs/{id_r}/importar",
            "Guarda los textos limpios en la base."
            + (" La tarea se cierra con el .zip." if es_modelo else " Cierra la tarea."),
        ))
    if es_modelo:
        importar.append((
            "modelo", f"run_{id_r}_modelo.zip", "zip", f"/runs/{id_r}/importar/modelo",
            "Guarda los tópicos y cierra la tarea.",
        ))

    descargas = [(csv, endpoint_csv), (config, f"/runs/{id_r}/exportar/yaml")]
    subir_modelo = []
    if modelo_a_subir is not None:
        archivo_modelo, id_mi = modelo_a_subir
        descargas.append((archivo_modelo, f"/model-instances/{id_mi}/modelo-entrenado"))
        subir_modelo.append(Paso(
            "Subí el modelo entrenado", EN_PC,
            f"scp -P {PUERTO_SCP} {_local(carpeta, archivo_modelo)} {destino}:{REMOTO_INPUT}",
            "powershell",
            f"El que entrenó la tarea #{entrenamiento} en tu PC. Te pide la contraseña.",
        ))

    return [
        Paso(
            "Bajá los archivos de la tarea",
            descargas=descargas,
            nota=(
                "Van a tu carpeta de descargas. Si ya tenías alguno con el mismo nombre, "
                "borralo antes: el navegador guardaría el nuevo como `(1)` y los comandos "
                "subirían el viejo."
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
        *subir_modelo,
        Paso("Entrá al cluster", EN_PC, f"ssh {usuario}@{HOST_SSH}", "powershell"),
        Paso(
            "Lanzá la corrida", EN_CLUSTER, f"bash {LANZAR} {id_r}",
            nota=f"{que_lanza} Si falta algo, avisa qué antes de mandar nada.",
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
        Paso(
            "Importalos",
            importar=importar,
            nota="El orden da igual." if len(importar) > 1 else None,
        ),
    ]


def mostrar_aviso(clave: str) -> None:
    """Muestra el aviso guardado en `st.session_state[clave]`, si hay.

    La cola corre adentro de un fragment que se refresca solo cada pocos
    segundos: un `st.error` suelto dura hasta ese refresco y no se llega a leer.
    Guardado en sesión, queda hasta la próxima acción. El valor es
    `(tipo, texto)`, con tipo "error" o "success".
    """
    aviso = st.session_state.get(clave)
    if aviso:
        tipo, texto = aviso
        (st.error if tipo == "error" else st.success)(texto)


def _importador(id_r: int, sufijo: str, archivo_esperado: str, tipo: str, endpoint: str, ayuda: str) -> None:
    archivo = st.file_uploader(
        f"Subí `{archivo_esperado}`", type=tipo, key=f"upload_{sufijo}_{id_r}", help=ayuda,
    )
    if st.button("📥 Importar", key=f"importar_{sufijo}_{id_r}",
                 disabled=archivo is None, use_container_width=True):
        with st.spinner("Importando..."):
            resultado, err = subir_archivo(endpoint, "archivo", archivo.name, archivo.getvalue())
        if err:
            # Sin rerun: el aviso se muestra acá abajo en esta misma pasada.
            st.session_state[f"aviso_import_{sufijo}_{id_r}"] = ("error", err)
        else:
            st.session_state.pop(f"aviso_import_{sufijo}_{id_r}", None)
            if resultado.get("status_r") == "FINISHED":
                # La tarea deja esta sección (y, con "Ocultar terminadas", la cola):
                # el aviso va arriba de todo.
                st.session_state["aviso_cola"] = (
                    "success", f"✅ Tarea #{id_r}: {resultado['mensaje']}"
                )
                st.session_state.pop(f"cobertura_{id_r}", None)
            else:
                st.session_state[f"csv_importado_{id_r}"] = True
                st.session_state[f"aviso_import_{sufijo}_{id_r}"] = ("success", f"✅ {resultado['mensaje']}")
            st.rerun()
    mostrar_aviso(f"aviso_import_{sufijo}_{id_r}")


def _render_paso(numero: int, paso: Paso, id_r: int) -> None:
    st.markdown(f"**{numero}. {paso.titulo}**" + (f" &nbsp; {paso.donde}" if paso.donde else ""))
    if paso.descargas:
        for col, (nombre, endpoint) in zip(st.columns(len(paso.descargas)), paso.descargas):
            col.link_button(f"⬇️ {nombre}", f"{API_PUBLICA}{endpoint}", use_container_width=True)
    if paso.comando:
        st.code(paso.comando, language=paso.lenguaje)
    if paso.importar:
        for col, spec in zip(st.columns(len(paso.importar)), paso.importar):
            with col:
                _importador(id_r, *spec)
    if paso.nota:
        st.caption(paso.nota)


def render_cluster(run: dict) -> None:
    """La sección "Correr en el cluster" de una tarea que espera su resultado."""
    id_r = run["id_r"]
    es_modelo = run["tipo"] == "modelo"
    entrenamiento = run.get("run_entrenamiento")
    modelo_a_subir = None
    if entrenamiento is not None and not run.get("entrenamiento_en_cluster"):
        if not run.get("modelo_en_pc"):
            st.warning(
                f"Esta tarea infiere con el modelo que entrenó la tarea #{entrenamiento} en "
                "una PC, pero no está en esta: no hay qué llevar al cluster. Tiene que "
                "estar en la carpeta `modelos/` del orquestador de procesamiento."
            )
            return
        modelo_a_subir = (run["modelo_en_pc"], run["id_mi"])

    clave = f"cobertura_{id_r}"
    if st.button(
        "🗂️ Preparar archivos", key=f"preparar_{id_r}", type="primary",
        help=(
            "Revisa cuánto de la tarea ya está preprocesado, para saber qué hay que "
            "mandar al cluster, y arma los pasos. En rangos grandes tarda unos segundos."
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
    st.markdown(resumen)

    usuario = usuario_cluster()
    if not usuario:
        st.warning(
            "Falta tu usuario del cluster: los comandos van con `<tu_usuario>`. Para que "
            "salgan completos, agregá `CLUSTER_USUARIO` a tu `.env` y recreá el frontend "
            "con `docker compose up -d frontend` (ver `.env.example`)."
        )
    pasos = armar_pasos(
        id_r, es_modelo, preprocesa, usuario or "<tu_usuario>", carpeta_local(), entrenamiento,
        csv_importado=st.session_state.get(f"csv_importado_{id_r}", False),
        modelo_a_subir=modelo_a_subir,
    )
    for numero, paso in enumerate(pasos, 1):
        _render_paso(numero, paso, id_r)

    if not carpeta_local():
        st.caption(
            "Los comandos de tu PC van sin ruta: corrélos parado en la carpeta donde bajaste "
            "los archivos, o configurá `CLUSTER_CARPETA_LOCAL` en tu `.env`."
        )


def necesita_traer_modelo(run: dict) -> bool:
    """Una tarea de entrenamiento que corrió en el cluster y cuyo modelo no está
    en esta PC: para inferir acá con su instancia, hay que traerlo."""
    return (
        bool((run.get("params_r") or {}).get("cluster"))
        and run["tipo"] == "modelo"
        and bool(run.get("is_training_r"))
        and run["status_r"] == "FINISHED"
        and not run.get("modelo_en_pc")
    )


def render_traer_modelo(run: dict) -> None:
    """Cómo traer a esta PC el modelo que entrenó la tarea en el cluster."""
    id_r = run["id_r"]
    archivo = f"run_{id_r}_modelo_entrenado.zip"
    st.caption(
        "Hace falta solo si vas a inferir con esta instancia en tu PC: el modelo "
        "quedó en el cluster."
    )
    st.markdown(f"**1. Bajalo del cluster** &nbsp; {EN_PC}")
    st.code(
        f"scp -P {PUERTO_SCP} {usuario_cluster() or '<tu_usuario>'}@{HOST_SCP}:"
        f"{REMOTO_OUTPUT}{archivo} {_local(carpeta_local())}",
        language="powershell",
    )
    st.caption("Te pide la contraseña.")
    st.markdown("**2. Importalo**")
    _importador(
        id_r, "entrenado", archivo, "zip", f"/runs/{id_r}/importar/modelo-entrenado",
        "Deja el modelo donde lo busca el orquestador local.",
    )
