"""El ejecutor de preprocesamiento del cluster, sin base: sus módulos (`config`,
`csv_io`) y el script entero, corrido como en el cluster.
"""

import csv
import json

import pytest
import yaml

from conftest import correr_script
from lib.preprocessing import apply
from lib.preprocessing.steps import available, step

CARPETA = "processing_standalone"
COLUMNAS = ["id_m", "red_social", "foro", "thread", "fecha", "mensaje", "id_t"]

# Lo que trae un CSV exportado: comas, comillas, saltos de línea, emojis.
MENSAJES = [
    "Hola @juan!!! mirá https://ejemplo.com 😀",
    'Dijo "jajajaja" y se fue, obvio',
    "Primera línea\nsegunda línea\r\ntercera",
    "NOOOO puede ser, xq???",
    "",
    "Partido del 20/09/2019 a las 21:00 #VamosUruguay",
] * 8  # 48 filas: varios lotes de 10

PASOS = [
    {"modulo": "clean_noise", "minusculas": True},
    {"modulo": "normalize_repetitions", "risas": "unificar"},
]


# ── Pasos de prueba ──────────────────────────────────────────────────────────
#
# Se registran en el mismo registro que los reales: así un pipeline del test
# puede hacer fallar mensajes o cortar la corrida a mitad.

class _Corte:
    """Corta la corrida (como un SIGTERM de SLURM) al llegar a `en` mensajes."""
    en: int | None = None
    vistos = 0


if "tests_falla" not in available():
    @step("tests_falla")
    def _falla(texto, params):
        # Pasa la prueba de arranque y falla en todos los mensajes de verdad.
        if texto.startswith("Prueba de arranque"):
            return texto
        raise ValueError("falla a propósito")

    @step("tests_corte")
    def _corte(texto, params):
        if not texto.startswith("Prueba de arranque") and _Corte.en is not None:
            _Corte.vistos += 1
            if _Corte.vistos >= _Corte.en:
                raise KeyboardInterrupt
        return texto


@pytest.fixture(autouse=True)
def _sin_corte():
    _Corte.en, _Corte.vistos = None, 0
    yield
    _Corte.en, _Corte.vistos = None, 0


# ── Archivos de entrada ──────────────────────────────────────────────────────

def escribir_entrada(ruta, mensajes=MENSAJES, columnas=COLUMNAS):
    with ruta.open("w", encoding="utf-8", newline="") as f:
        escritor = csv.writer(f)
        escritor.writerow(columnas)
        for i, mensaje in enumerate(mensajes, start=1):
            fila = {"id_m": 1000 + i, "red_social": "Reddit", "foro": "r/uruguay",
                    "thread": "Hilo", "fecha": "2019-03-01 12:00:00", "mensaje": mensaje, "id_t": 7}
            escritor.writerow([fila[c] for c in columnas])
    return ruta


def escribir_config(ruta, pasos=PASOS, **extra):
    ruta.write_text(yaml.safe_dump({**extra, "pipeline": {"name": "prueba", "steps": pasos}},
                                   allow_unicode=True), encoding="utf-8")
    return ruta


def leer_salida(ruta):
    with ruta.open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


@pytest.fixture
def entrada(tmp_path):
    return escribir_entrada(tmp_path / "entrada.csv")


@pytest.fixture
def ejecutar(processing_standalone, tmp_path):
    """`procesar_csv` con los pasos dados, como lo llama `main.procesar`."""
    from lib.joblog import JobLog

    def correr(ruta_entrada, pasos=PASOS, *, salida="salida.csv", lote=10, **opciones):
        resueltos = [(p["modulo"], p) for p in pasos]
        return processing_standalone.csv_io.procesar_csv(
            ruta_entrada, tmp_path / salida, resueltos, lote, JobLog("tests", "standalone"),
            huella_config=processing_standalone.config.huella_config(resueltos), **opciones)
    return correr


# ── config.py ────────────────────────────────────────────────────────────────

def test_cargar_config_resuelve_los_pasos(processing_standalone, tmp_path):
    pasos, datos = processing_standalone.config.cargar_config(
        escribir_config(tmp_path / "c.yaml", run={"id_r": 12}))
    assert [modulo for modulo, _ in pasos] == ["clean_noise", "normalize_repetitions"]
    assert processing_standalone.config.metadata_run(datos) == {"id_r": 12}


@pytest.mark.parametrize("contenido", [
    None,                                         # no existe
    "pipeline: [esto no cierra",                  # YAML roto
    "otra_cosa: 1",                               # sin pipeline
    "pipeline:\n  steps:\n    - modulo: no_existe",
])
def test_cargar_config_rechaza_configuraciones_invalidas(processing_standalone, tmp_path, contenido):
    ruta = tmp_path / "c.yaml"
    if contenido is not None:
        ruta.write_text(contenido, encoding="utf-8")
    with pytest.raises(processing_standalone.config.ErrorDeConfiguracion):
        processing_standalone.config.cargar_config(ruta)


def test_la_huella_depende_de_los_pasos_y_no_del_bloque_run(processing_standalone, tmp_path):
    config = processing_standalone.config
    huella = lambda ruta: config.huella_config(config.cargar_config(ruta)[0])  # noqa: E731

    base = huella(escribir_config(tmp_path / "a.yaml"))
    assert huella(escribir_config(tmp_path / "b.yaml", run={"exportado_el": "otro día"})) == base
    otros = [{**PASOS[0], "minusculas": False}, PASOS[1]]
    assert huella(escribir_config(tmp_path / "c.yaml", pasos=otros)) != base


def test_prueba_de_arranque_corta_si_un_paso_no_puede_correr(processing_standalone):
    from lib.joblog import JobLog

    log = JobLog("tests", "arranque")
    assert processing_standalone.config.probar_pasos([("clean_noise", {})], log) >= 0
    with pytest.raises(processing_standalone.config.ErrorAlInicializarPasos, match="#1"):
        processing_standalone.config.probar_pasos(
            [("identity", {}), ("delete_stopwords", {"archivo": "no_existe.txt"})], log)


# ── csv_io.py ────────────────────────────────────────────────────────────────

def test_cada_fila_sale_en_orden_con_su_texto_procesado(ejecutar, entrada, tmp_path):
    resultado = ejecutar(entrada)

    filas = leer_salida(tmp_path / "salida.csv")
    assert resultado.procesadas == len(MENSAJES) == len(filas)
    assert list(filas[0]) == COLUMNAS + ["mensaje_procesado"]
    pasos = [(p["modulo"], p) for p in PASOS]
    for fila, mensaje in zip(filas, MENSAJES):
        assert fila["mensaje"] == mensaje  # el CSV no cambia el texto, ni los \r\n
        assert fila["mensaje_procesado"] == apply(mensaje, pasos)
    # Terminó bien: no quedan ni el parcial ni el checkpoint.
    assert not (tmp_path / "salida.csv.parcial").exists()
    assert not (tmp_path / "salida.csv.checkpoint.json").exists()


def test_csv_sin_las_columnas_del_contrato_se_rechaza(processing_standalone, ejecutar, tmp_path):
    entrada = escribir_entrada(tmp_path / "e.csv", columnas=["id_m", "mensaje"])
    with pytest.raises(processing_standalone.csv_io.ErrorDeEsquemaCSV, match="red_social"):
        ejecutar(entrada)


def test_fila_con_columnas_de_mas_sale_vacia_y_no_corta(ejecutar, entrada, tmp_path):
    with entrada.open("a", encoding="utf-8", newline="") as f:
        f.write("9999,Reddit,r/uruguay,Hilo,2019-03-01,coma,sin comillas,7\n")
    resultado = ejecutar(entrada)

    ultima = leer_salida(tmp_path / "salida.csv")[-1]
    assert ultima["id_m"] == "9999" and ultima["mensaje_procesado"] == ""
    assert resultado.fallidas == 1


def test_un_mensaje_que_falla_queda_vacio_y_la_corrida_sigue(ejecutar, tmp_path):
    entrada = escribir_entrada(tmp_path / "e.csv", mensajes=["bien"] * 5)
    resultado = ejecutar(entrada, [{"modulo": "tests_falla"}])
    assert resultado.fallidas == 5  # menos de 20 filas: no corta
    assert all(f["mensaje_procesado"] == "" for f in leer_salida(tmp_path / "salida.csv"))


def test_demasiados_fallos_en_un_lote_cortan_sin_escribirlo(processing_standalone, ejecutar, entrada, tmp_path):
    with pytest.raises(processing_standalone.csv_io.DemasiadosFallos):
        ejecutar(entrada, [{"modulo": "tests_falla"}], lote=25, max_fallos_lote=50)
    parcial = tmp_path / "salida.csv.parcial"
    assert parcial.exists() and len(leer_salida(parcial)) == 0
    assert not (tmp_path / "salida.csv").exists()


def test_un_parcial_no_se_pisa_sin_reanudar(processing_standalone, ejecutar, entrada, tmp_path):
    (tmp_path / "salida.csv.parcial").write_text("algo", encoding="utf-8")
    with pytest.raises(processing_standalone.csv_io.ErrorDeReanudacion, match="--reanudar"):
        ejecutar(entrada)


def _cortar_a_mitad(ejecutar, entrada, en=25):
    pasos = [*PASOS, {"modulo": "tests_corte"}]
    _Corte.en = en
    with pytest.raises(KeyboardInterrupt):
        ejecutar(entrada, pasos)
    _Corte.en = None
    return pasos


def test_reanudar_da_la_misma_salida_que_una_corrida_entera(ejecutar, entrada, tmp_path):
    pasos = _cortar_a_mitad(ejecutar, entrada)
    checkpoint = json.loads((tmp_path / "salida.csv.checkpoint.json").read_text(encoding="utf-8"))
    assert checkpoint["filas"] == 20  # dos lotes de 10 confirmados

    # Lo que quedó a medio escribir después del checkpoint se descarta.
    with (tmp_path / "salida.csv.parcial").open("a", encoding="utf-8") as f:
        f.write("1021,Reddit,r/uruguay,Hilo,2019-03-01,lote a medio escri")

    resultado = ejecutar(entrada, pasos, reanudar=True)
    assert resultado.retomadas == 20 and resultado.procesadas == len(MENSAJES) - 20

    ejecutar(entrada, pasos, salida="entera.csv")
    assert (tmp_path / "salida.csv").read_bytes() == (tmp_path / "entera.csv").read_bytes()


def test_no_se_reanuda_con_otra_configuracion(processing_standalone, ejecutar, entrada):
    _cortar_a_mitad(ejecutar, entrada)
    with pytest.raises(processing_standalone.csv_io.ErrorDeReanudacion, match="configuración"):
        ejecutar(entrada, PASOS, reanudar=True)


def test_no_se_reanuda_con_otra_entrada(processing_standalone, ejecutar, entrada, tmp_path):
    pasos = _cortar_a_mitad(ejecutar, entrada)
    otra = escribir_entrada(tmp_path / "otra.csv")
    with pytest.raises(processing_standalone.csv_io.ErrorDeReanudacion, match="otro CSV"):
        ejecutar(otra, pasos, reanudar=True)


def test_reanudar_una_salida_completa_no_hace_nada(ejecutar, entrada, tmp_path):
    ejecutar(entrada)
    antes = (tmp_path / "salida.csv").read_bytes()
    assert ejecutar(entrada, reanudar=True).ya_completa
    assert (tmp_path / "salida.csv").read_bytes() == antes


# ── El script, como en el cluster ────────────────────────────────────────────

def test_script_termina_bien_y_deja_el_resumen(entrada, tmp_path):
    proceso = correr_script(CARPETA, "--input", entrada, "--config", escribir_config(tmp_path / "c.yaml"),
                            "--output", tmp_path / "salida.csv", "--resumen", tmp_path / "resumen.txt")
    assert proceso.returncode == 0, proceso.stdout + proceso.stderr
    assert len(leer_salida(tmp_path / "salida.csv")) == len(MENSAJES)
    resumen = (tmp_path / "resumen.txt").read_text(encoding="utf-8")
    assert "Estado:" in resumen and "OK" in resumen
    assert f"Filas en la salida: {len(MENSAJES)}" in " ".join(resumen.split())


@pytest.mark.parametrize("caso, codigo", [
    ("sin_entrada", 2),
    ("lote_cero", 1),
    ("config_invalida", 1),
    ("csv_sin_columnas", 2),
    ("paso_que_no_arranca", 4),
])
def test_script_devuelve_el_codigo_de_salida_documentado(tmp_path, caso, codigo):
    entrada = escribir_entrada(tmp_path / "e.csv")
    config = escribir_config(tmp_path / "c.yaml")
    extra = []
    if caso == "sin_entrada":
        entrada = tmp_path / "no_existe.csv"
    elif caso == "lote_cero":
        extra = ["--batch-size", "0"]
    elif caso == "config_invalida":
        config.write_text("pipeline: [roto", encoding="utf-8")
    elif caso == "csv_sin_columnas":
        entrada = escribir_entrada(tmp_path / "e.csv", columnas=["id_m", "mensaje"])
    elif caso == "paso_que_no_arranca":
        config = escribir_config(tmp_path / "c.yaml", pasos=[{"modulo": "delete_stopwords", "archivo": "no.txt"}])

    proceso = correr_script(CARPETA, "--input", entrada, "--config", config,
                            "--output", tmp_path / "salida.csv", "--resumen", tmp_path / "r.txt", *extra)
    assert proceso.returncode == codigo, proceso.stdout + proceso.stderr
    assert f"código {codigo}" in (tmp_path / "r.txt").read_text(encoding="utf-8")


def test_demasiados_fallos_devuelven_codigo_5(processing_standalone, entrada, tmp_path):
    # En el mismo proceso: el paso que falla está registrado sólo acá.
    config = escribir_config(tmp_path / "c.yaml", pasos=[{"modulo": "tests_falla"}])
    codigo = processing_standalone.main.main([
        "--input", str(entrada), "--config", str(config), "--output", str(tmp_path / "s.csv"),
        "--batch-size", "25"])
    assert codigo == 5


def test_el_script_no_importa_la_base():
    """Corre en el cluster, donde no hay MariaDB: no puede importar db_manager."""
    import subprocess
    import sys

    from conftest import ORQUESTADORES

    codigo = (f"import sys; sys.path.insert(0, {str(ORQUESTADORES / CARPETA)!r}); import main; "
              "print(sorted(m for m in sys.modules if m.startswith(('lib.db_manager', 'sqlalchemy', 'pymysql'))))")
    salida = subprocess.run([sys.executable, "-c", codigo], capture_output=True, text=True, check=True)
    assert salida.stdout.strip() == "[]"
