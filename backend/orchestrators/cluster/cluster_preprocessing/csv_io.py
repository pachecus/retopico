"""
Contrato del CSV (ver README, sección "Contrato del CSV") y el loop de
lectura/escritura incremental, lote a lote, con checkpoint para poder
reanudar una corrida cortada (ver README, "Reanudar una corrida").
"""

import csv
import json
import os
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from lib.joblog import JobLog
from lib.preprocessing import apply

# Columnas que tiene que traer el CSV de entrada. Solo id_m y mensaje se usan
# para procesar; el resto viaja intacto al output (ver README, sección
# "Contrato del CSV") para no perder trazabilidad fuera de la base.
COLUMNAS_ENTRADA_REQUERIDAS = ["id_m", "red_social", "foro", "thread", "fecha", "mensaje"]

# `restkey` explícito: si una fila trae más campos que el encabezado (el caso
# típico es una coma sin comillar dentro de "mensaje"), csv.DictReader los
# junta bajo esta clave en vez de perderlos en silencio o hacer explotar el
# DictWriter de salida más abajo con una clave inesperada.
_CLAVE_CAMPOS_EXTRA = "_campos_sin_declarar"

# El módulo csv corta por default los campos de más de 128 KB con un
# `_csv.Error` que no es por mensaje: tira abajo la corrida entera (código 3)
# al primer post largo. 2**31 - 1 y no sys.maxsize porque en Windows el
# límite es un `long` de C de 32 bits.
csv.field_size_limit(2**31 - 1)

# Con menos filas que esto, un porcentaje de fallos no dice nada (el último
# lote de un CSV puede tener 3 filas).
_MIN_FILAS_PARA_CORTAR = 20


class ErrorDeEsquemaCSV(Exception):
    """El CSV de entrada no tiene las columnas esperadas. Exit code 2."""


class ErrorDeReanudacion(Exception):
    """No se puede arrancar o reanudar sin arriesgar la salida de una
    corrida anterior. Exit code 1."""


class DemasiadosFallos(Exception):
    """Un lote falló por encima del umbral: probablemente un problema que
    afecta a todos los mensajes, no a uno puntual. Exit code 5."""


@dataclass
class ResultadoCSV:
    procesadas: int = 0  # filas procesadas en esta corrida
    retomadas: int = 0  # filas que ya estaban en la salida parcial
    fallidas: int = 0  # en esta corrida
    ya_completa: bool = False
    segundos_procesando: float = 0.0

    @property
    def filas_en_salida(self) -> int:
        return self.retomadas + self.procesadas


def rutas_de_salida(ruta_salida: Path) -> tuple[Path, Path]:
    """`(parcial, checkpoint)`: mientras la corrida no termina, la salida se
    escribe en `<salida>.parcial` y el avance en `<salida>.checkpoint.json`.
    Recién al terminar bien, el parcial se renombra a `<salida>`: si existe
    `<salida>`, está completa.
    """
    return (
        ruta_salida.with_name(ruta_salida.name + ".parcial"),
        ruta_salida.with_name(ruta_salida.name + ".checkpoint.json"),
    )


def _validar_columnas_csv(fieldnames: list[str] | None, ruta_csv: Path) -> None:
    if fieldnames is None:
        raise ErrorDeEsquemaCSV(f"El CSV de entrada '{ruta_csv}' está vacío (sin encabezado).")

    faltantes = [c for c in COLUMNAS_ENTRADA_REQUERIDAS if c not in fieldnames]
    if faltantes:
        raise ErrorDeEsquemaCSV(
            f"Al CSV de entrada '{ruta_csv}' le faltan columnas requeridas: {faltantes}. "
            f"Esperadas: {COLUMNAS_ENTRADA_REQUERIDAS}. Encontradas: {fieldnames}."
        )


class _ContadorDeBytes:
    """Envuelve el archivo de entrada y cuenta los bytes leídos, para
    estimar el avance (% y tiempo restante) sin una pasada previa que cuente
    filas: con millones de mensajes, contar antes de procesar son minutos.
    """

    def __init__(self, archivo):
        self._archivo = archivo
        self.bytes_leidos = 0

    def __iter__(self):
        for linea in self._archivo:
            self.bytes_leidos += len(linea.encode("utf-8"))
            yield linea


def _escribir_checkpoint(ruta: Path, datos: dict) -> None:
    # Escritura atómica: si el job muere a mitad de esto, queda el
    # checkpoint anterior entero, nunca uno a medio escribir.
    temporal = ruta.with_name(ruta.name + ".tmp")
    temporal.write_text(json.dumps(datos, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(temporal, ruta)


def _preparar_reanudacion(
    ruta_entrada: Path,
    ruta_salida: Path,
    huella_config: str,
    reanudar: bool,
    log: JobLog,
) -> int | None:
    """Decide desde qué fila arranca la corrida, según lo que haya en disco.

    Devuelve cuántas filas de la entrada ya están en el parcial (0 si se
    arranca de cero) o None si la salida ya está completa y no hay nada que
    hacer.
    """
    parcial, checkpoint = rutas_de_salida(ruta_salida)

    if not reanudar:
        if parcial.exists():
            raise ErrorDeReanudacion(
                f"Hay una salida parcial de una corrida anterior ({parcial}). Para "
                "continuarla, volvé a correr con --reanudar (o REANUDAR=1); para "
                "empezar de cero, borrala a mano junto con su .checkpoint.json. "
                "No se pisa sola para no perder horas de procesamiento."
            )
        return 0

    if not parcial.exists():
        if ruta_salida.exists():
            log.info("ya_completa", detalle=f"{ruta_salida} ya existe y no hay parcial: no hay nada que reanudar.")
            return None
        log.info("reanudar_sin_parcial", detalle="no hay salida parcial previa; se arranca de cero.")
        return 0

    if not checkpoint.exists():
        # El job murió antes de terminar el primer lote: no hay nada
        # confirmado en el parcial.
        log.warning("reanudar_sin_checkpoint", detalle="hay parcial pero no checkpoint; se arranca de cero.")
        parcial.unlink()
        return 0

    datos = json.loads(checkpoint.read_text(encoding="utf-8"))
    if datos.get("entrada") != str(ruta_entrada.resolve()):
        raise ErrorDeReanudacion(
            f"El parcial es de otro CSV de entrada ({datos.get('entrada')}), no de "
            f"{ruta_entrada.resolve()}. Reanudar mezclaría mensajes de dos entradas."
        )
    if datos.get("huella_config") != huella_config:
        raise ErrorDeReanudacion(
            "La configuración cambió desde que se generó el parcial: reanudar dejaría "
            "una salida procesada con dos pipelines distintos. Usá la configuración "
            "original o arrancá de cero."
        )

    # Lo escrito después del último checkpoint (un lote a medio escribir
    # cuando SLURM cortó el job) se descarta: esas filas se vuelven a
    # procesar.
    with parcial.open("r+b") as f:
        f.truncate(datos["bytes"])

    log.info("reanudando", filas_retomadas=datos["filas"], checkpoint_del=datos.get("actualizado"))
    return datos["filas"]


def procesar_csv(
    ruta_entrada: Path,
    ruta_salida: Path,
    pasos: list[tuple[str, dict]],
    tamano_lote: int,
    log: JobLog,
    *,
    huella_config: str,
    reanudar: bool = False,
    max_fallos_lote: float = 50.0,
) -> ResultadoCSV:
    """Lee `ruta_entrada`, aplica `pasos` a cada mensaje y escribe
    `ruta_salida` con la columna extra `mensaje_procesado`.

    Lectura y escritura incremental, lote a lote: no se acumula el CSV
    entero en memoria (ver README, "Por qué lotes y no todo en memoria" —
    pensado para volúmenes tipo los 12,5M de mensajes de
    lib/nlp_processor/README.md). Después de cada lote se actualiza el
    checkpoint, así una corrida cortada se puede continuar con `reanudar`.

    Cada fila de entrada produce exactamente una de salida, en el mismo
    orden (las fallidas salen con `mensaje_procesado` vacío). Por eso, para
    reanudar alcanza con saltear las primeras N filas de la entrada, sin
    guardar en memoria qué `id_m` ya se procesaron.
    """
    resultado = ResultadoCSV()
    parcial, checkpoint = rutas_de_salida(ruta_salida)
    ruta_salida.parent.mkdir(parents=True, exist_ok=True)

    filas_a_saltear = _preparar_reanudacion(ruta_entrada, ruta_salida, huella_config, reanudar, log)
    if filas_a_saltear is None:
        resultado.ya_completa = True
        return resultado
    resultado.retomadas = filas_a_saltear

    tamano_entrada = ruta_entrada.stat().st_size or 1

    with ruta_entrada.open(encoding="utf-8", newline="") as f_in:
        contador = _ContadorDeBytes(f_in)
        lector = csv.DictReader(contador, restkey=_CLAVE_CAMPOS_EXTRA)
        _validar_columnas_csv(lector.fieldnames, ruta_entrada)

        columnas_salida = list(lector.fieldnames) + ["mensaje_procesado"]

        for _ in range(filas_a_saltear):
            if next(lector, None) is None:
                raise ErrorDeReanudacion(
                    f"El checkpoint dice que ya se procesaron {filas_a_saltear} filas, "
                    "pero la entrada tiene menos. ¿Cambió el CSV de entrada?"
                )

        # Para la velocidad y el tiempo restante cuenta sólo lo procesado en
        # esta corrida, no lo retomado (que se saltea en segundos).
        inicio = time.monotonic()
        bytes_al_inicio = contador.bytes_leidos

        modo = "a" if filas_a_saltear else "w"
        with parcial.open(modo, encoding="utf-8", newline="") as f_out:
            escritor = csv.DictWriter(f_out, fieldnames=columnas_salida)
            if not filas_a_saltear:
                escritor.writeheader()

            def _procesar_lote(lote: list[dict]) -> None:
                fallidas_lote = 0
                for fila in lote:
                    campos_extra = fila.pop(_CLAVE_CAMPOS_EXTRA, None)
                    if campos_extra is not None:
                        # Fila con más campos de los que declara el encabezado:
                        # probablemente una coma sin comillar dentro de
                        # "mensaje" en el CSV de origen. No se adivina dónde
                        # va cada pedazo — se deja constancia y se sigue con
                        # el resto del lote, en vez de tirar abajo la corrida
                        # entera o escribir una fila con datos mal alineados.
                        fallidas_lote += 1
                        fila["mensaje_procesado"] = ""
                        log.warning(
                            "fila_malformada",
                            id_m=fila.get("id_m"),
                            detalle=(
                                "la fila tiene más columnas de las declaradas en el "
                                "encabezado; probable coma sin comillar dentro de "
                                "'mensaje' en el CSV de origen."
                            ),
                            campos_extra=campos_extra,
                        )
                        continue
                    try:
                        fila["mensaje_procesado"] = apply(fila.get("mensaje") or "", pasos)
                    except Exception as e:
                        # Un mensaje roto no tira abajo todo el backfill: se
                        # deja constancia en el log y en el CSV de salida
                        # (columna vacía), y se sigue con el resto del lote.
                        fallidas_lote += 1
                        fila["mensaje_procesado"] = ""
                        log.warning(
                            "mensaje_fallido",
                            id_m=fila.get("id_m"),
                            error=f"{type(e).__name__}: {e}",
                        )

                # Si falla una proporción grande del lote, el problema no es
                # un mensaje raro sino algo que afecta a todos (se agotó la
                # cuota de una API, un modelo que dejó de responder). Seguir
                # sería recorrer millones de filas para producir columnas
                # vacías. El lote no se escribe: al reanudar se reprocesa.
                porcentaje = 100 * fallidas_lote / len(lote)
                if len(lote) >= _MIN_FILAS_PARA_CORTAR and porcentaje > max_fallos_lote:
                    raise DemasiadosFallos(
                        f"Fallaron {fallidas_lote} de {len(lote)} mensajes del lote "
                        f"({porcentaje:.0f}%, umbral {max_fallos_lote:.0f}%). Se corta la "
                        "corrida; revisá los eventos 'mensaje_fallido' del log y, una vez "
                        "resuelto, seguí con --reanudar."
                    )

                escritor.writerows(lote)
                f_out.flush()
                os.fsync(f_out.fileno())
                resultado.procesadas += len(lote)
                resultado.fallidas += fallidas_lote

                _escribir_checkpoint(checkpoint, {
                    "filas": resultado.filas_en_salida,
                    "bytes": os.fstat(f_out.fileno()).st_size,
                    "entrada": str(ruta_entrada.resolve()),
                    "huella_config": huella_config,
                    "actualizado": datetime.now().isoformat(timespec="seconds"),
                })

                transcurrido = time.monotonic() - inicio
                avance = contador.bytes_leidos / tamano_entrada
                bytes_esta_corrida = contador.bytes_leidos - bytes_al_inicio
                restante_min = None
                if bytes_esta_corrida > 0:
                    restante_min = round(
                        transcurrido * (tamano_entrada - contador.bytes_leidos) / bytes_esta_corrida / 60, 1
                    )
                log.info(
                    "progreso",
                    filas_en_salida=resultado.filas_en_salida,
                    fallidas=resultado.fallidas,
                    avance_pct=round(100 * avance, 1),
                    mensajes_por_seg=round(resultado.procesadas / transcurrido, 1) if transcurrido else None,
                    restante_min=restante_min,
                    secs=log.segundos,
                )

            lote: list[dict] = []
            for fila in lector:
                lote.append(fila)
                if len(lote) >= tamano_lote:
                    _procesar_lote(lote)
                    lote = []
            if lote:
                _procesar_lote(lote)  # último lote, puede ser más chico que tamano_lote

    # Recién acá la salida está completa: el parcial pasa a ser la salida y
    # el checkpoint ya no hace falta.
    os.replace(parcial, ruta_salida)
    checkpoint.unlink(missing_ok=True)

    resultado.segundos_procesando = round(time.monotonic() - inicio, 1)
    return resultado
