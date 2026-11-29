"""
Ejecución de un modelo de tópicos
=================================
Propósito:
----------
Lo que hace falta para correr un modelo, sin saber de dónde vienen los textos ni
adónde va el resultado: instanciar la clase, agrupar por hilo si la configuración lo
pide, calcular los embeddings si el modelo los necesita, entrenar (o cargar el
artefacto ya entrenado), inferir y devolver tópicos y asignaciones en memoria.

Lo usan el orquestador de procesamiento (que lee los textos de la base y guarda el
resultado en ella) y el ejecutor del cluster (que lee un CSV y deja archivos). Por
eso vive acá y no en ninguno de los dos: así un mismo modelo da lo mismo por
cualquiera de los dos caminos, sin que la base ni la API tengan que conocer cómo se
agrupan los documentos.

Convenciones que esperan las clases de modelo, además de `BaseTopicModel`:
- El constructor acepta `log=` (un `JobLog` o `None`).
- `save(ruta)` y el método de clase `load(ruta, log=None)` serializan y restauran
  el modelo entrenado.
- Opcionales: `REQUIERE_EMBEDDINGS = True` si `fit`/`transform` necesitan
  `embeddings=` (o el método de clase `requiere_embeddings(hiperparametros)`,
  si depende de cómo está configurada la instancia, como en el modelo LLM);
  `ACEPTA_CONFIG_CARGA = True` si el constructor y `load` aceptan
  `carga=` (un `ConfigCarga`: en qué dispositivo y con qué precisión cargar un
  modelo de HuggingFace); y `EXTENSION_ARTEFACTO` (por defecto `".pkl"`; `""` si
  el modelo se guarda en un directorio).
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Sequence

import numpy as np

from ..dominio.ejecucion import deriva_hilos
from .models.base import sin_log
from .resultado import Asignaciones, normalizar_asignaciones

# Claves de `params_mi` que no son hiperparámetros del algoritmo sino cómo se
# ejecuta. Se quitan antes de instanciar el modelo.
CLAVES_DE_EJECUCION = (
    "unidad", "derivar_hilos", "embeddings", "embeddings_largos",
    "dispositivo", "precision", "trust_remote_code", "hilos",
)

# Unidades sobre las que puede trabajar un modelo.
UNIDADES_SOPORTADAS = ("mensaje", "hilo")

# Qué hacer con un texto más largo de lo que lee el modelo de embeddings (ver
# `embeddings.encoder_hf`).
LARGOS = ("cortar", "promediar")

DISPOSITIVOS = ("cpu", "cuda")
PRECISIONES = ("float32", "bfloat16")


@dataclass(frozen=True)
class ConfigEmbeddings:
    """Qué modelo de embeddings usar y cómo.

    Attributes:
        modelo: Nombre en el Hub de HuggingFace o ruta local.
        normalizar: Si los vectores se normalizan a norma 1.
        max_seq_length: Tokens máximos por texto; `None` deja el del modelo.
        batch_size: Textos por lote dentro del modelo.
        largos: Qué hacer con un texto que pasa de `max_seq_length`: `"cortar"`
            (el modelo lee el principio) o `"promediar"` (se parte en tramos y el
            vector es el promedio de los tramos).
    """

    modelo: str
    normalizar: bool = False
    max_seq_length: int | None = None
    batch_size: int = 64
    largos: str = "cortar"


@dataclass(frozen=True)
class ConfigCarga:
    """Cómo se carga un modelo de HuggingFace en la máquina donde corre. No cambia
    el resultado, por eso no se guarda con el modelo entrenado: se puede entrenar
    con una configuración e inferir con otra.

    El dispositivo nunca se elige solo: la GPU se usa sólo si se pide. `hilos` en
    `None` deja todos los núcleos; en el cluster lo fija el ejecutor con los de
    SLURM.
    """

    dispositivo: str = "cpu"
    precision: str = "float32"
    trust_remote_code: bool = False
    hilos: int | None = None


@dataclass(frozen=True)
class ConfigEjecucion:
    """Cómo se ejecuta una instancia de modelo, aparte de sus hiperparámetros.

    Attributes:
        unidad: Qué es un documento para el modelo: `"mensaje"` o `"hilo"`.
        derivar_hilos: Si además de `message_dt` se calcula `thread_dt` a partir
            de los mensajes. Por defecto `True` (y cuando `unidad == "hilo"` se
            fuerza a `True` para que `thread_dt` reciba la asignación del hilo).
        embeddings: Modelo de embeddings, para los modelos que los necesitan.
        carga: Cómo cargar el modelo, para los que declaran `ACEPTA_CONFIG_CARGA`.
    """

    unidad: str = "mensaje"
    derivar_hilos: bool = True
    embeddings: ConfigEmbeddings | None = None
    carga: ConfigCarga = ConfigCarga()


def _config_embeddings(valor: Any, largos: Any = None) -> ConfigEmbeddings | None:
    """La configuración de `embeddings`, con `embeddings_largos` (que en la
    instancia va aparte, porque el formulario no edita un objeto) adentro."""
    if largos is not None and largos not in LARGOS:
        raise ValueError(f"'embeddings_largos' tiene que ser uno de {LARGOS}, no {largos!r}.")
    if valor is None:
        return None
    if isinstance(valor, str):
        valor = {"modelo": valor}
    if (
        not isinstance(valor, dict)
        or not isinstance(valor.get("modelo"), str)
        or not valor["modelo"]
    ):
        raise ValueError(
            "'embeddings' tiene que ser el nombre de un modelo de HuggingFace o un "
            "objeto con al menos 'modelo'."
        )
    desconocidas = set(valor) - {"modelo", "normalizar", "max_seq_length", "batch_size", "largos"}
    if desconocidas:
        raise ValueError(
            f"'embeddings' tiene claves desconocidas: {sorted(desconocidas)}."
        )
    if largos is not None:
        valor = {**valor, "largos": largos}
    if valor.get("largos", "cortar") not in LARGOS:
        raise ValueError(f"'largos' tiene que ser uno de {LARGOS}, no {valor['largos']!r}.")
    return ConfigEmbeddings(**valor)


def _config_carga(hiperparametros: dict) -> ConfigCarga:
    """Saca de `hiperparametros` las claves de carga y las valida."""
    carga = ConfigCarga(
        dispositivo=hiperparametros.pop("dispositivo", "cpu"),
        precision=hiperparametros.pop("precision", "float32"),
        trust_remote_code=hiperparametros.pop("trust_remote_code", False),
        hilos=hiperparametros.pop("hilos", None),
    )
    if carga.dispositivo not in DISPOSITIVOS:
        raise ValueError(f"'dispositivo' tiene que ser uno de {DISPOSITIVOS}, no {carga.dispositivo!r}.")
    if carga.precision not in PRECISIONES:
        raise ValueError(f"'precision' tiene que ser una de {PRECISIONES}, no {carga.precision!r}.")
    if not isinstance(carga.trust_remote_code, bool):
        raise ValueError(
            f"'trust_remote_code' tiene que ser verdadero o falso, no {carga.trust_remote_code!r}."
        )
    if carga.hilos is not None and (
        isinstance(carga.hilos, bool) or not isinstance(carga.hilos, int) or carga.hilos < 1
    ):
        raise ValueError(f"'hilos' tiene que ser un entero mayor que 0, no {carga.hilos!r}.")
    return carga


def separar_config(params: dict | None) -> tuple[dict, ConfigEjecucion]:
    """Divide `params_mi` en hiperparámetros del modelo y configuración de ejecución.

    Devuelve `(hiperparametros, config)`. Los hiperparámetros son lo que se pasa
    tal cual al constructor de la clase; `params` no se modifica.

    Raises:
        ValueError: Si alguna clave de ejecución (`unidad`, `derivar_hilos`,
            `embeddings`, `embeddings_largos`, `dispositivo`, `precision`,
            `trust_remote_code`, `hilos`) tiene un valor no válido.
    """
    hiperparametros = dict(params or {})
    unidad = hiperparametros.pop("unidad", "mensaje")
    derivar_hilos = hiperparametros.pop("derivar_hilos", True)
    embeddings = _config_embeddings(
        hiperparametros.pop("embeddings", None), hiperparametros.pop("embeddings_largos", None)
    )
    carga = _config_carga(hiperparametros)

    if unidad not in UNIDADES_SOPORTADAS:
        raise ValueError(
            f"La unidad {unidad!r} no está soportada. "
            f"Valores válidos: {', '.join(UNIDADES_SOPORTADAS)}."
        )
    if not isinstance(derivar_hilos, bool):
        raise ValueError(
            f"'derivar_hilos' tiene que ser verdadero o falso, no {derivar_hilos!r}."
        )

    return hiperparametros, ConfigEjecucion(
        unidad=unidad,
        derivar_hilos=deriva_hilos(unidad, derivar_hilos),
        embeddings=embeddings,
        carga=carga,
    )


def _agrupar_por_hilo(
    texts: Sequence[str],
    ids: Sequence[int],
    ids_hilo: Sequence[int],
) -> tuple[list[int], list[str], dict[int, list[int]]]:
    """Agrupa mensajes `(id_m, texto)` por su `id_t` para modelos con `unidad='hilo'`.

    Ordena los hilos por `id_t` ascendente y, dentro de cada hilo, ordena sus
    mensajes por `id_m` ascendente y concatena sus textos limpios con `" "`.

    Returns:
        Tupla `(ids_t, textos_hilos, posiciones_por_hilo)` donde
        `posiciones_por_hilo` mapea cada `id_t` a los índices en `ids` de los
        mensajes que lo componen.
    """
    if not (len(texts) == len(ids) == len(ids_hilo)):
        raise ValueError(
            "texts, ids e ids_hilo tienen que tener el mismo largo "
            f"({len(texts)}, {len(ids)}, {len(ids_hilo)})."
        )

    por_hilo: dict[int, list[tuple[int, int, str]]] = {}
    vistos: set[int] = set()
    for pos, (id_m_raw, id_t_raw, texto) in enumerate(zip(ids, ids_hilo, texts)):
        id_m = int(id_m_raw)
        id_t = int(id_t_raw)
        if id_m in vistos:
            raise ValueError(f"El id de mensaje {id_m} está repetido.")
        vistos.add(id_m)
        por_hilo.setdefault(id_t, []).append((id_m, pos, (texto or "").strip()))

    ids_t: list[int] = []
    textos_hilos: list[str] = []
    posiciones_por_hilo: dict[int, list[int]] = {}
    for id_t in sorted(por_hilo):
        ordenados = sorted(por_hilo[id_t], key=lambda item: item[0])
        ids_t.append(id_t)
        textos_hilos.append(" ".join(t for _, _, t in ordenados if t))
        posiciones_por_hilo[id_t] = [pos for _, pos, _ in ordenados]

    return ids_t, textos_hilos, posiciones_por_hilo


def _expandir_asignaciones_a_mensajes(
    asig_hilos: Asignaciones,
    ids_mensajes: Sequence[int],
    posiciones_por_hilo: dict[int, list[int]],
) -> Asignaciones:
    """Propaga el `(topic_idx, score)` de cada hilo a los mensajes que lo integran."""
    n_mensajes = len(ids_mensajes)
    topic_idx = np.empty(n_mensajes, dtype=np.int64)
    scores = np.empty(n_mensajes, dtype=np.float64)

    for id_t, t_idx, score in zip(
        asig_hilos.ids.tolist(),
        asig_hilos.topic_idx.tolist(),
        asig_hilos.scores.tolist(),
    ):
        posiciones = posiciones_por_hilo[int(id_t)]
        topic_idx[posiciones] = int(t_idx)
        scores[posiciones] = float(score)

    return Asignaciones(
        ids=ids_mensajes,
        topic_idx=topic_idx,
        scores=scores,
    )


def ruta_artefacto(directorio: str | Path, id_mi: int, clase: type) -> Path:
    """Dónde se guarda el modelo entrenado de una instancia.

    `modelo_{id_mi}` más la extensión que declare la clase (`.pkl` por defecto;
    BERTopic y el ETM se guardan en un directorio, sin extensión).
    """
    ext = getattr(clase, "EXTENSION_ARTEFACTO", ".pkl")
    return Path(directorio) / f"modelo_{id_mi}{ext}"


def _encoder_por_defecto(config: ConfigEmbeddings):
    from .embeddings import SentenceTransformerEncoder

    return SentenceTransformerEncoder(
        config.modelo,
        normalizar=config.normalizar,
        max_seq_length=config.max_seq_length,
        batch_size=config.batch_size,
        largos=config.largos,
    )


@dataclass(frozen=True)
class ResultadoModelo:
    """Lo que devuelve `ejecutar_modelo`.

    Attributes:
        topicos: La salida de `get_topics()`, tal cual.
        asignaciones: Un tópico por mensaje (`id_m`), ya normalizado. Cuando el
            modelo corre con `unidad == "hilo"`, cada mensaje recibe el tópico y
            el score asignado a su hilo.
    """

    topicos: list[dict[str, Any]]
    asignaciones: Asignaciones


def ejecutar_modelo(
    clase: type,
    hiperparametros: dict,
    texts: Sequence[str],
    ids: Sequence[int],
    *,
    ids_hilo: Sequence[int] | None = None,
    entrenar: bool,
    ruta_artefacto: Path,
    config: ConfigEjecucion | None = None,
    directorio_embeddings: str | Path | None = None,
    compartir_embeddings: bool = False,
    crear_encoder: Callable[[ConfigEmbeddings], Any] | None = None,
    log: Any = None,
) -> ResultadoModelo:
    """Entrena o carga un modelo, lo aplica a los textos y devuelve el resultado.

    Si `config.unidad == "hilo"`, agrupa los mensajes por `ids_hilo` antes de
    entrenar/inferir y luego expande las asignaciones de cada hilo a sus mensajes,
    de modo que `ResultadoModelo.asignaciones` queda siempre indexado por `ids`
    (`id_m`).

    Args:
        clase: Clase del modelo (subclase de `BaseTopicModel`).
        hiperparametros: Argumentos del constructor, sin las claves de ejecución
            (ver `separar_config`).
        texts: Textos ya limpios, uno por mensaje.
        ids: Identificador de cada mensaje (`id_m`), en el orden de `texts`.
        ids_hilo: Identificador del hilo (`id_t`) de cada mensaje, en el orden de
            `texts`. Requerido cuando `config.unidad == "hilo"`.
        entrenar: Si es verdadero, entrena sobre los documentos y guarda el modelo
            en `ruta_artefacto`; si es falso, carga el que está en esa ruta.
        ruta_artefacto: Dónde se guarda o se lee el modelo entrenado.
        config: Configuración de ejecución. Hace falta `config.embeddings` si la
            clase declara `REQUIERE_EMBEDDINGS`.
        directorio_embeddings: Dónde se guardan los embeddings (`.npy`). Si ya hay
            un cálculo del mismo modelo sobre los mismos ids, se reutiliza; si hay
            uno incompleto, se retoma.
        compartir_embeddings: Si es verdadero, `directorio_embeddings` es una base
            común a varios runs y cada cálculo va a su propio subdirectorio, con el
            nombre del modelo y una huella de los textos (ver
            `embeddings.directorio_compartido`): los runs que embeben lo mismo
            calculan una sola vez. Dos runs que calculan el mismo a la vez se pisan,
            así que no se lanzan juntos.
        crear_encoder: Construye el encoder a partir de `config.embeddings`. Por
            defecto, `SentenceTransformerEncoder`. Solo para reemplazarlo en pruebas.
        log: Un `JobLog`, o `None` para no registrar nada.

    Raises:
        FileNotFoundError: Si no se entrena y no existe el artefacto.
        ValueError: Si la clase necesita embeddings y falta su configuración o el
            directorio, o si `config.unidad == "hilo"` y no se pasa `ids_hilo`.
    """
    log = log if log is not None else sin_log
    config = config or ConfigEjecucion()
    ruta = Path(ruta_artefacto)

    # Todo lo que puede fallar por configuración se chequea antes de calcular los
    # embeddings: el error tiene que aparecer al arrancar, no después de horas.
    if callable(getattr(clase, "requiere_embeddings", None)):
        requiere_embeddings = clase.requiere_embeddings(hiperparametros)
    else:
        requiere_embeddings = getattr(clase, "REQUIERE_EMBEDDINGS", False)
    if requiere_embeddings:
        if config.embeddings is None:
            raise ValueError(
                f"{clase.__name__} necesita embeddings: falta 'embeddings' en los "
                "parámetros de la instancia (el nombre de un modelo de HuggingFace)."
            )
        if directorio_embeddings is None:
            raise ValueError(
                f"{clase.__name__} necesita un directorio_embeddings."
            )

    posiciones_por_hilo: dict[int, list[int]] | None = None
    if config.unidad == "hilo":
        if ids_hilo is None:
            raise ValueError(
                "Para ejecutar con unidad='hilo' hace falta pasar 'ids_hilo'."
            )
        ids_modelo, textos_modelo, posiciones_por_hilo = _agrupar_por_hilo(
            texts, ids, ids_hilo
        )
        log.info(
            "hilos_agrupados",
            mensajes=len(ids),
            hilos=len(ids_modelo),
        )
    else:
        ids_modelo = list(ids)
        textos_modelo = list(texts)

    # La configuración de carga sólo llega a las clases que la declaran; si una
    # instancia de otro modelo la trae, se avisa en vez de ignorarla callada.
    extra_carga: dict[str, Any] = {}
    if getattr(clase, "ACEPTA_CONFIG_CARGA", False):
        extra_carga["carga"] = config.carga
    elif config.carga != ConfigCarga():
        log.warning(
            "config_carga_ignorada",
            detalle=f"{clase.__name__} no usa dispositivo, precision, trust_remote_code ni hilos.",
        )

    if entrenar:
        log.info("entrenamiento_inicio", hiperparametros=hiperparametros)
        modelo = clase(**hiperparametros, log=log, **extra_carga)
    else:
        if not ruta.exists():
            raise FileNotFoundError(
                f"No hay un modelo entrenado en {ruta}. "
                "Primero hay que correr un run de entrenamiento con esa instancia."
            )
        log.info("modelo_cargando", ruta=str(ruta))
        modelo = clase.load(ruta, log=log, **extra_carga)

    extra: dict[str, Any] = {}
    if requiere_embeddings:
        from .embeddings import directorio_compartido, generar_embeddings

        if compartir_embeddings:
            cfg = config.embeddings
            directorio_embeddings = directorio_compartido(
                directorio_embeddings, cfg.modelo, ids_modelo, textos_modelo,
                normalizar=cfg.normalizar, max_seq_length=cfg.max_seq_length,
                largos=cfg.largos,
            )
        log.info("embeddings_directorio", directorio=str(directorio_embeddings),
                 compartido=compartir_embeddings)
        encoder = (crear_encoder or _encoder_por_defecto)(config.embeddings)
        calculados = generar_embeddings(
            textos_modelo, ids_modelo, directorio_embeddings, encoder, log=log
        )
        extra["embeddings"] = calculados.emb

    if entrenar:
        modelo.fit(textos_modelo, ids=ids_modelo, **extra)
        ruta.parent.mkdir(parents=True, exist_ok=True)
        modelo.save(ruta)
        log.info("modelo_guardado", ruta=str(ruta))

    crudo = modelo.transform(textos_modelo, ids=ids_modelo, **extra)
    topicos = modelo.get_topics()
    asig_modelo = normalizar_asignaciones(crudo, ids_modelo)

    if posiciones_por_hilo is not None:
        asignaciones = _expandir_asignaciones_a_mensajes(
            asig_modelo, ids, posiciones_por_hilo
        )
    else:
        asignaciones = asig_modelo

    log.info(
        "inferencia_completa",
        documentos=len(asig_modelo),
        mensajes_asignados=len(asignaciones),
        unidad=config.unidad,
        topicos=len(topicos),
        secs=log.segundos,
    )
    return ResultadoModelo(topicos=topicos, asignaciones=asignaciones)
