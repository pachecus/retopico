"""El ejecutor de modelos del cluster, sin base: la lectura del corpus y de la
configuración, el formato del resultado y el script entero con LDA.
"""

import csv
import json

import numpy as np
import pytest
import yaml

from conftest import PARAMS_LDA, correr_script

CARPETA = "modeling_standalone"

FUTBOL = "gol partido cuadro hinchada clásico estadio jugador técnico"
LLUVIA = "lluvia frío invierno paraguas temporal viento nube pronóstico"


def escribir_corpus(ruta, n=40, columnas=("id_m", "mensaje_procesado", "id_t"), filas_extra=()):
    rng = np.random.default_rng(0)
    with ruta.open("w", encoding="utf-8", newline="") as f:
        escritor = csv.writer(f)
        escritor.writerow(columnas)
        for i in range(n):
            tema = (FUTBOL if i % 2 == 0 else LLUVIA).split()
            fila = {"id_m": 500 + i, "mensaje_procesado": " ".join(rng.choice(tema, 5, replace=False)),
                    "id_t": 90 + i // 4}
            escritor.writerow([fila.get(c, "x") for c in columnas])
        for fila in filas_extra:
            f.write(fila + "\n")
    return ruta


def escribir_config(ruta, **modelo):
    bloque = {"nombre": "LDA", "id_mi": 3, "entrenar": True, "params": PARAMS_LDA, **modelo}
    ruta.write_text(yaml.safe_dump({"run": {"id_r": 77}, "modelo": bloque}, allow_unicode=True),
                    encoding="utf-8")
    return ruta


@pytest.fixture
def log():
    from lib.joblog import JobLog
    return JobLog("tests", "modeling_standalone")


# ── csv_io.py ────────────────────────────────────────────────────────────────

def test_leer_corpus_saltea_vacios_y_malformados(modeling_standalone, log, tmp_path):
    ruta = escribir_corpus(tmp_path / "c.csv", n=10, filas_extra=[
        "900,,1",            # texto vacío
        "no_es_id,gol,1",    # id_m no entero
        "901,gol,1,de más",  # más campos que el encabezado
    ])
    corpus = modeling_standalone.csv_io.leer_corpus(ruta, "mensaje_procesado", log)
    assert corpus.ids == list(range(500, 510))
    assert corpus.filas_leidas == 13 and corpus.omitidos_vacios == 1 and corpus.filas_malformadas == 2
    assert corpus.ids_hilo is None


def test_leer_corpus_por_hilo_exige_id_t(modeling_standalone, log, tmp_path):
    csv_io = modeling_standalone.csv_io
    corpus = csv_io.leer_corpus(escribir_corpus(tmp_path / "c.csv", n=8), "mensaje_procesado", log, unidad="hilo")
    assert corpus.ids_hilo == [90, 90, 90, 90, 91, 91, 91, 91]

    sin_hilo = escribir_corpus(tmp_path / "s.csv", columnas=("id_m", "mensaje_procesado"))
    with pytest.raises(csv_io.ErrorDeEsquemaCSV, match="id_t"):
        csv_io.leer_corpus(sin_hilo, "mensaje_procesado", log, unidad="hilo")


def test_leer_corpus_rechaza_ids_repetidos(modeling_standalone, log, tmp_path):
    ruta = escribir_corpus(tmp_path / "c.csv", n=4, filas_extra=["500,gol repetido,1"])
    with pytest.raises(modeling_standalone.csv_io.ErrorDeEsquemaCSV, match="más de una vez"):
        modeling_standalone.csv_io.leer_corpus(ruta, "mensaje_procesado", log)


def test_leer_corpus_sin_ningun_texto_falla(modeling_standalone, log, tmp_path):
    ruta = escribir_corpus(tmp_path / "c.csv", n=0, filas_extra=["1,,1"])
    with pytest.raises(modeling_standalone.csv_io.ErrorDeEsquemaCSV, match="ningún texto"):
        modeling_standalone.csv_io.leer_corpus(ruta, "mensaje_procesado", log)


# ── config.py ────────────────────────────────────────────────────────────────

def test_cargar_config_separa_hiperparametros_y_ejecucion(modeling_standalone, tmp_path):
    config, datos = modeling_standalone.config.cargar_config(escribir_config(tmp_path / "c.yaml"))
    assert config.nombre == "LDA" and config.id_mi == 3 and config.entrenar
    assert "unidad" not in config.hiperparametros and config.ejecucion.unidad == "mensaje"
    assert modeling_standalone.config.metadata_run(datos) == {"id_r": 77}


@pytest.mark.parametrize("modelo", [
    {"nombre": "word2vec"},
    {"nombre": ""},
    {"entrenar": "si"},
    {"id_mi": "tres"},
    {"params": {**PARAMS_LDA, "num_topics": 0}},
    {"params": {**PARAMS_LDA, "unidad": "parrafo"}},
    {"params": {**PARAMS_LDA, "parametro_que_no_existe": 1}},
])
def test_cargar_config_rechaza_bloques_invalidos(modeling_standalone, tmp_path, modelo):
    with pytest.raises(modeling_standalone.config.ErrorDeConfiguracion):
        modeling_standalone.config.cargar_config(escribir_config(tmp_path / "c.yaml", **modelo))


def test_cargar_config_sin_bloque_modelo(modeling_standalone, tmp_path):
    ruta = tmp_path / "c.yaml"
    ruta.write_text("pipeline: {}", encoding="utf-8")
    with pytest.raises(modeling_standalone.config.ErrorDeConfiguracion, match="modelo"):
        modeling_standalone.config.cargar_config(ruta)


# ── resultado_modelo ─────────────────────────────────────────────────────────

def test_el_resultado_se_lee_igual_que_se_escribio(tmp_path):
    from lib.resultado_modelo import ErrorDeSalida, escribir_salida, leer_salida

    topicos = [{"topic_id": 0, "words": [("gol", 0.5)]}, {"topic_id": -1, "name": "Sin tópico",
                                                          "words": [], "is_outlier": True}]
    escribir_salida(tmp_path, topicos, [1, 2, 3], [0, -1, 0], [0.9, 0.1, 0.8], {"run": {"id_r": 5}})
    salida = leer_salida(tmp_path)
    assert salida.manifiesto["completo"] and salida.manifiesto["outliers"] == 1
    assert salida.manifiesto["run"] == {"id_r": 5}
    assert len(salida.topicos) == 2 and len(salida.asignaciones) == 3

    with pytest.raises(ValueError):
        escribir_salida(tmp_path / "otra", topicos, [1], [7], [0.5], {})
    (tmp_path / "manifest.json").unlink()
    with pytest.raises(ErrorDeSalida):
        leer_salida(tmp_path)


# ── El script, como en el cluster ────────────────────────────────────────────

def _correr(entrada, config, salida, *extra):
    return correr_script(CARPETA, "--input", entrada, "--config", config, "--salida", salida, *extra)


@pytest.mark.lento
def test_script_entrena_y_deja_el_resultado_completo(tmp_path):
    entrada = escribir_corpus(tmp_path / "c.csv")
    proceso = _correr(entrada, escribir_config(tmp_path / "c.yaml"), tmp_path / "salida")
    assert proceso.returncode == 0, proceso.stdout + proceso.stderr

    salida = tmp_path / "salida"
    manifiesto = json.loads((salida / "manifest.json").read_text(encoding="utf-8"))
    assert manifiesto["completo"] and manifiesto["documentos"] == 40
    assert manifiesto["run"] == {"id_r": 77} and manifiesto["modelo"]["nombre"] == "LDA"
    assert (salida / "modelo.pkl").is_file()
    assert len(json.loads((salida / "topics.json").read_text(encoding="utf-8"))) == 3


@pytest.mark.lento
def test_script_infiere_con_el_modelo_entrenado(tmp_path):
    entrada = escribir_corpus(tmp_path / "c.csv")
    assert _correr(entrada, escribir_config(tmp_path / "e.yaml"), tmp_path / "entrenado").returncode == 0

    config = escribir_config(tmp_path / "i.yaml", entrenar=False)
    sin_modelo = _correr(entrada, config, tmp_path / "inferencia")
    assert sin_modelo.returncode == 1 and "--modelo-entrenado" in sin_modelo.stdout

    proceso = _correr(entrada, config, tmp_path / "inferencia", "--modelo-entrenado",
                      tmp_path / "entrenado" / "modelo.pkl")
    assert proceso.returncode == 0, proceso.stdout + proceso.stderr
    asignaciones = lambda d: (tmp_path / d / "assignments.csv").read_text(encoding="utf-8")  # noqa: E731
    assert asignaciones("inferencia") == asignaciones("entrenado")


@pytest.mark.lento
def test_script_no_pisa_un_resultado_sin_sobrescribir(tmp_path):
    entrada, config = escribir_corpus(tmp_path / "c.csv"), escribir_config(tmp_path / "c.yaml")
    assert _correr(entrada, config, tmp_path / "salida").returncode == 0
    otra = _correr(entrada, config, tmp_path / "salida")
    assert otra.returncode == 1 and "--sobrescribir" in otra.stdout
    assert _correr(entrada, config, tmp_path / "salida", "--sobrescribir").returncode == 0


@pytest.mark.parametrize("caso, codigo", [
    ("sin_entrada", 2),
    ("hilos_cero", 1),
    ("config_invalida", 1),
    ("csv_sin_columnas", 2),
])
def test_script_devuelve_el_codigo_de_salida_documentado(tmp_path, caso, codigo):
    entrada = escribir_corpus(tmp_path / "c.csv", n=4)
    config = escribir_config(tmp_path / "c.yaml")
    extra = []
    if caso == "sin_entrada":
        entrada = tmp_path / "no_existe.csv"
    elif caso == "hilos_cero":
        extra = ["--hilos", "0"]
    elif caso == "config_invalida":
        config = escribir_config(tmp_path / "c.yaml", nombre="word2vec")
    elif caso == "csv_sin_columnas":
        entrada = escribir_corpus(tmp_path / "c.csv", columnas=("id_m", "otro_texto"))
    proceso = _correr(entrada, config, tmp_path / "salida", *extra)
    assert proceso.returncode == codigo, proceso.stdout + proceso.stderr
    assert not (tmp_path / "salida" / "manifest.json").exists()


def test_el_script_no_importa_la_base():
    import subprocess
    import sys

    from conftest import ORQUESTADORES

    codigo = (f"import sys; sys.path.insert(0, {str(ORQUESTADORES / CARPETA)!r}); import main; "
              "print(sorted(m for m in sys.modules if m.startswith(('lib.db_manager', 'sqlalchemy', 'pymysql'))))")
    salida = subprocess.run([sys.executable, "-c", codigo], capture_output=True, text=True, check=True)
    assert salida.stdout.strip() == "[]"
