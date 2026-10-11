"""
Ejecución de un modelo de tópicos
=================================
Propósito:
----------
Lo que hace falta para correr un modelo, sin saber de dónde vienen los textos ni
adónde va el resultado: instanciar la clase, calcular los embeddings si el modelo
los necesita, entrenar (o cargar el artefacto ya entrenado), inferir y devolver
tópicos y asignaciones en memoria.

Lo usan el orquestador de procesamiento (que lee los textos de la base y guarda el
resultado en ella) y el ejecutor del cluster (que lee un CSV y deja archivos). Por
eso vive acá y no en ninguno de los dos: así un mismo modelo da lo mismo por
cualquiera de los dos caminos.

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

from .resultado import Asignaciones, normalizar_asignaciones

# Claves de `params_mi` que no son hiperparámetros del algoritmo sino cómo se
# ejecuta. Se quitan antes de instanciar el modelo.
CLAVES_DE_EJECUCION = (
    "unidad", "derivar_hilos", "embeddings",
    "dispositivo", "precision", "trust_remote_code", "hilos",
)

# Unidades sobre las que puede trabajar un modelo. Hoy solo el mensaje.
UNIDADES_SOPORTADAS = ("mensaje",)

DISPOSITIVOS = ("cpu", "cuda")
PRECISIONES = ("float32", "bfloat16")


class _SinLog:
    """Absorbe las llamadas de log cuando no se pasa un `JobLog`."""

    def info(self, _event: str, **_campos: Any) -> None: ...      # noqa: E704
    def warning(self, _event: str, **_campos: Any) -> None: ...    # noqa: E704
    def error(self, _event: str, **_campos: Any) -> None: ...      # noqa: E704

    @property
    def segundos(self) -> float:
        return 0.0


@dataclass(frozen=True)
class ConfigEmbeddings:
    """Qué modelo de embeddings usar y cómo.

    Attributes:
        modelo: Nombre en el Hub de HuggingFace o ruta local.
        normalizar: Si los vectores se normalizan a norma 1.
        max_seq_length: Tokens máximos por texto; `None` deja el del modelo.
        batch_size: Textos por lote dentro del modelo.
    """

    modelo: str
    normalizar: bool = False
    max_seq_length: int | None = None
    batch_size: int = 64


@dataclass(frozen=True)
class ConfigCarga:
    """Cómo se carga un modelo de HuggingFace en la máquina donde corre. No cambia
    qué resultado da el modelo, por eso no se guarda con el modelo entrenado: se
    puede entrenar con una configuración e inferir con otra.

    Attributes:
        dispositivo: `"cpu"` o `"cuda"`. Nunca se elige solo: la GPU se usa sólo
            si se pide.
        precision: `"float32"` o `"bfloat16"` (la mitad de memoria).
        trust_remote_code: Si se permite ejecutar el código propio que algunos
            modelos traen en el Hub.
        hilos: Hilos de `torch`. `None` deja el valor por defecto (todos los
            núcleos). En el cluster lo fija el ejecutor con los núcleos de SLURM.
    """

    dispositivo: str = "cpu"
    precision: str = "float32"
    trust_remote_code: bool = False
    hilos: int | None = None


@dataclass(frozen=True)
class ConfigEjecucion:
    """Cómo se ejecuta una instancia de modelo, aparte de sus hiperparámetros.

    Attributes:
        unidad: Qué es un documento: `"mensaje"`. Se agregarán otras.
        derivar_hilos: Si además de la asignación por mensaje se calcula la de
            cada hilo a partir de ella. Por defecto sí, que es lo que siempre
            hizo el orquestador.
        embeddings: Modelo de embeddings, para los modelos que los necesitan.
        carga: Cómo cargar el modelo, para los que declaran `ACEPTA_CONFIG_CARGA`.
    """

    unidad: str = "mensaje"
    derivar_hilos: bool = True
    embeddings: ConfigEmbeddings | None = None
    carga: ConfigCarga = ConfigCarga()


def _config_embeddings(valor: Any) -> ConfigEmbeddings | None:
    if valor is None:
        return None
    if isinstance(valor, str):
        valor = {"modelo": valor}
    if not isinstance(valor, dict) or not isinstance(valor.get("modelo"), str) or not valor["modelo"]:
        raise ValueError(
            "'embeddings' tiene que ser el nombre de un modelo de HuggingFace o un "
            "objeto con al menos 'modelo'."
        )
    desconocidas = set(valor) - {"modelo", "normalizar", "max_seq_length", "batch_size"}
    if desconocidas:
        raise ValueError(f"'embeddings' tiene claves desconocidas: {sorted(desconocidas)}.")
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
            `embeddings`, `dispositivo`, `precision`, `trust_remote_code`,
            `hilos`) tiene un valor no válido.
    """
    hiperparametros = dict(params or {})
    unidad = hiperparametros.pop("unidad", "mensaje")
    derivar_hilos = hiperparametros.pop("derivar_hilos", True)
    embeddings = _config_embeddings(hiperparametros.pop("embeddings", None))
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
        unidad=unidad, derivar_hilos=derivar_hilos, embeddings=embeddings, carga=carga,
    )


def ruta_artefacto(directorio: str | Path, id_mi: int, clase: type) -> Path:
    """Dónde se guarda el modelo entrenado de una instancia.

    `modelo_{id_mi}` más la extensión que declare la clase (`.pkl` por defecto;
    BERTopic se guarda en un directorio, sin extensión).
    """
    return Path(directorio) / f"modelo_{id_mi}{getattr(clase, 'EXTENSION_ARTEFACTO', '.pkl')}"


def _encoder_por_defecto(config: ConfigEmbeddings):
    from .embeddings import SentenceTransformerEncoder

    return SentenceTransformerEncoder(
        config.modelo,
        normalizar=config.normalizar,
        max_seq_length=config.max_seq_length,
        batch_size=config.batch_size,
    )


@dataclass(frozen=True)
class ResultadoModelo:
    """Lo que devuelve `ejecutar_modelo`.

    Attributes:
        topicos: La salida de `get_topics()`, tal cual.
        asignaciones: Un tópico por documento, ya normalizado.
    """

    topicos: list[dict[str, Any]]
    asignaciones: Asignaciones


def ejecutar_modelo(
    clase: type,
    hiperparametros: dict,
    texts: Sequence[str],
    ids: Sequence[int],
    *,
    entrenar: bool,
    ruta_artefacto: Path,
    config: ConfigEjecucion | None = None,
    directorio_embeddings: str | Path | None = None,
    crear_encoder: Callable[[ConfigEmbeddings], Any] | None = None,
    log: Any = None,
) -> ResultadoModelo:
    """Entrena o carga un modelo, lo aplica a los textos y devuelve el resultado.

    Args:
        clase: Clase del modelo (subclase de `BaseTopicModel`).
        hiperparametros: Argumentos del constructor, sin las claves de ejecución
            (ver `separar_config`).
        texts: Textos ya limpios, uno por documento.
        ids: Identificador de cada documento, en el orden de `texts`.
        entrenar: Si es verdadero, entrena sobre `texts` y guarda el modelo en
            `ruta_artefacto`; si es falso, carga el que está en esa ruta.
        ruta_artefacto: Dónde se guarda o se lee el modelo entrenado.
        config: Configuración de ejecución. Hace falta `config.embeddings` si la
            clase declara `REQUIERE_EMBEDDINGS`.
        directorio_embeddings: Dónde se guardan los embeddings (`.npy`). Si ya hay
            un cálculo del mismo modelo sobre los mismos ids, se reutiliza; si hay
            uno incompleto, se retoma.
        crear_encoder: Construye el encoder a partir de `config.embeddings`. Por
            defecto, `SentenceTransformerEncoder`. Solo para reemplazarlo en pruebas.
        log: Un `JobLog`, o `None` para no registrar nada.

    Raises:
        FileNotFoundError: Si no se entrena y no existe el artefacto.
        ValueError: Si la clase necesita embeddings y falta su configuración o el
            directorio.
    """
    log = log if log is not None else _SinLog()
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
            raise ValueError(f"{clase.__name__} necesita un directorio_embeddings.")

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
        from .embeddings import generar_embeddings

        encoder = (crear_encoder or _encoder_por_defecto)(config.embeddings)
        calculados = generar_embeddings(texts, ids, directorio_embeddings, encoder, log=log)
        extra["embeddings"] = calculados.emb

    if entrenar:
        modelo.fit(texts, ids=ids, **extra)
        ruta.parent.mkdir(parents=True, exist_ok=True)
        modelo.save(ruta)
        log.info("modelo_guardado", ruta=str(ruta))

    crudo = modelo.transform(texts, ids=ids, **extra)
    topicos = modelo.get_topics()
    asignaciones = normalizar_asignaciones(crudo, ids)
    log.info(
        "inferencia_completa",
        documentos=len(asignaciones),
        topicos=len(topicos),
        secs=log.segundos,
    )
    return ResultadoModelo(topicos=topicos, asignaciones=asignaciones)
