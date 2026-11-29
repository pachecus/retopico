"""La lógica de `components/`, sin dibujar nada.

Lo que procesa resultados de la API (calidad de tópicos, el Sankey) se prueba con
resultados reales: las evaluaciones de un run de la base de prueba, que dejan los
tests del backend (`run_terminado` y la tarea del cluster).
"""

import io
import tarfile

import pytest
import requests

from components import api, calidad_topicos, cluster, colores, fuentes, grilla, idioma, sankey, ui
from conftest import leer


# ── Resultados reales de la API ──────────────────────────────────────────────

@pytest.fixture(scope="module")
def run_evaluado():
    """El run más nuevo con todos los métodos del catálogo terminados: sus resultados y su ficha."""
    por_run = {}
    for ev in leer("/evaluations"):
        if ev["status_ev"] == "FINISHED" and not ev["error"]:
            por_run.setdefault(ev["id_r"], set()).add(ev["name_em"])
    catalogo = {m["name_em"] for m in leer("/evaluation-methods")}
    completos = [id_r for id_r, metodos in por_run.items() if metodos == catalogo]
    if not completos:
        pytest.skip("No hay ningún run evaluado: corré antes los tests del backend")
    id_r = max(completos)
    resultados = calidad_topicos.finished_results(leer(f"/runs/{id_r}/evaluations"))
    return {"id_r": id_r, "resultados": resultados, "ficha": leer(f"/runs/{id_r}/exportar/ficha")}


@pytest.mark.api
def test_una_fila_por_topico_con_todas_las_metricas(run_evaluado):
    resultados = run_evaluado["resultados"]
    filas = calidad_topicos.topic_rows(resultados, run_evaluado["ficha"]["topics"])

    ids_flow = set(resultados["source_flow"]["per_topic"])
    assert {f["id_dt"] for f in filas} == ids_flow
    # El número de tópico es el mismo que usa el Sankey.
    numeros = sankey.topic_numbers(resultados["source_flow"]["per_topic"])
    assert all(f["number"] == numeros[f["id_dt"]] for f in filas)
    assert sum(f["share"] for f in filas if f["share"]) == pytest.approx(100, abs=0.1)
    reales = [f for f in filas if not f["is_outlier"]]
    assert reales and all(f["npmi"] is not None and f["lift"] is not None and f["words"] for f in reales)


@pytest.mark.api
def test_el_grupo_sin_topico_no_dispara_alertas(run_evaluado):
    filas = calidad_topicos.topic_rows(run_evaluado["resultados"], run_evaluado["ficha"]["topics"])
    for fila in filas:
        if fila["is_outlier"]:
            assert fila["alerts"] == []


@pytest.mark.api
def test_resumen_y_colores_de_una_metrica(run_evaluado):
    filas = calidad_topicos.topic_rows(run_evaluado["resultados"], run_evaluado["ficha"]["topics"])
    resumen = calidad_topicos.metric_summary(filas, "npmi")
    valores = [f["npmi"] for f in filas if f["npmi"] is not None]
    assert resumen["topics"] == len(valores)
    assert min(valores) <= resumen["median"] <= max(valores)

    colores = calidad_topicos.metric_colors(filas, "npmi")
    assert set(colores) == {f["id_dt"] for f in filas}
    assert all(c.startswith("#") and len(c) == 7 for c in colores.values())
    leyenda = calidad_topicos.metric_legend(filas, "npmi")
    assert leyenda["values"] == (min(valores), max(valores))


@pytest.mark.api
def test_pares_parecidos_son_de_tópicos_del_run(run_evaluado):
    filas = calidad_topicos.topic_rows(run_evaluado["resultados"], run_evaluado["ficha"]["topics"])
    ids = {f["id_dt"] for f in filas}
    for par in calidad_topicos.similar_pairs(run_evaluado["resultados"], filas):
        assert par["a"]["id_dt"] in ids and par["b"]["id_dt"] in ids and 0 <= par["value"] <= 1


@pytest.mark.api
@pytest.mark.parametrize("nivel", sorted(sankey.LEVELS))
def test_el_sankey_conserva_los_mensajes(run_evaluado, nivel):
    flujo = run_evaluado["resultados"]["source_flow"]
    datos = sankey.build_sankey(flujo, nivel)
    total = flujo["global"]["messages"]
    entra_a_topicos = sum(v for v, t in zip(datos["value"], datos["target"])
                          if datos["labels"][t].startswith("T"))
    assert entra_a_topicos == total
    assert len(datos["source"]) == len(datos["target"]) == len(datos["value"]) == len(datos["link_hover"])


@pytest.mark.api
def test_el_sankey_filtra_topicos_y_junta_foros(run_evaluado):
    flujo = run_evaluado["resultados"]["source_flow"]
    un_topico = sorted(flujo["per_topic"], key=int)[0]
    datos = sankey.build_sankey(flujo, sankey.LEVEL_FORUM, top_forums=0, topics={un_topico})
    destinos = {datos["labels"][t] for t in datos["target"]}
    assert len(destinos) == 1
    assert all(datos["labels"][s].startswith("Otros (") for s in datos["source"])
    with pytest.raises(ValueError):
        sankey.build_sankey(flujo, "por_hora")


# ── Calidad de tópicos, con casos armados ────────────────────────────────────

def _fila(**valores):
    base = {"lift": 2.0, "better_elsewhere": 0.1, "exclusive_words": 8, "npmi": 0.2,
            "similarity": 0.1, "zero_coverage": 0.3, "words_evaluated": 10, "share": 5.0}
    return {**base, **valores}


@pytest.mark.parametrize("valores, alerta", [
    ({"lift": 0.8}, "random"),
    ({"better_elsewhere": 0.6, "exclusive_words": 2}, "catchall"),
    ({"npmi": -0.1}, "incoherent"),
    ({"similarity": 0.7}, "similar"),
    ({"zero_coverage": 0.05}, "template"),
    ({"words_evaluated": 3}, "few_words"),
    ({"share": 0.2}, "marginal"),
])
def test_cada_alerta_salta_con_su_umbral(valores, alerta):
    assert calidad_topicos.topic_alerts(_fila(**valores)) == [alerta]


def test_un_topico_sano_no_tiene_alertas_y_las_metricas_faltantes_no_disparan():
    assert calidad_topicos.topic_alerts(_fila()) == []
    assert calidad_topicos.topic_alerts({k: None for k in _fila()}) == []


def test_finished_results_deja_afuera_lo_que_no_termino():
    evaluaciones = [
        {"name_em": "a", "status_ev": "FINISHED", "results_ev": {"global": {}}},
        {"name_em": "b", "status_ev": "ERROR", "results_ev": {"error": "x"}},
        {"name_em": "c", "status_ev": "FINISHED", "results_ev": {"error": "x"}},
        {"name_em": "d", "status_ev": "READY", "results_ev": None},
    ]
    assert list(calidad_topicos.finished_results(evaluaciones)) == ["a"]


# ── Grid search ──────────────────────────────────────────────────────────────

ENTERO = {"type": ["integer"], "minimum": 1, "maximum": 100}
NUMERO = {"type": ["number"]}
TEXTO = {"type": ["string", "null"]}


@pytest.mark.parametrize("texto, prop, valores", [
    ("5, 10, 5", ENTERO, [5, 10]),
    ("0.5, 1e-3", NUMERO, [0.5, 0.001]),
    ('"cortar", \'promediar\'', TEXTO, ["cortar", "promediar"]),
    ('"a, b", null', TEXTO, ["a, b", None]),
    ('"", "x",', TEXTO, ["", "x"]),
])
def test_parsear_valores_validos(texto, prop, valores):
    assert grilla.parsear_valores(texto, prop) == (valores, None)


@pytest.mark.parametrize("texto, prop, motivo", [
    ("0,5", NUMERO, "ambiguo"),
    ("nan", NUMERO, "finito"),
    ("1.5", ENTERO, "entero"),
    ("0", ENTERO, "mínimo"),
    ("500", ENTERO, "máximo"),
    ("null", ENTERO, "null"),
    ("", ENTERO, "al menos un valor"),
    ("cortar", TEXTO, "comillas"),
    ('"a" "b"', TEXTO, "coma"),
    ('"sin cerrar', TEXTO, "sin cerrar"),
])
def test_parsear_valores_invalidos(texto, prop, motivo):
    valores, error = grilla.parsear_valores(texto, prop)
    assert valores == [] and motivo in error


def test_texto_inicial_sale_del_default_del_schema():
    assert grilla.texto_inicial({"type": ["integer"], "default": 20}) == "20"
    assert grilla.texto_inicial({"type": ["string"], "default": "cortar"}) == '"cortar"'
    assert grilla.texto_inicial({"type": ["string"], "default": 'dice "hola"'}) == "'dice \"hola\"'"
    assert grilla.texto_inicial({"type": ["number", "null"]}) == "null"


def test_las_combinaciones_de_una_grilla():
    valores = {"num_topics": [10, 20, 30], "alpha": [0.1, 0.5], "seed": [42]}
    combinaciones = grilla.expandir(valores)
    assert grilla.cantidad(valores) == len(combinaciones) == 6
    assert grilla.barridos(valores) == ["num_topics", "alpha"]
    assert {"num_topics": 30, "alpha": 0.5, "seed": 42} in combinaciones

    nombres, error = grilla.nombrar("lda", combinaciones, grilla.barridos(valores))
    assert error is None and len(set(nombres)) == 6
    assert nombres[0] == "lda · num_topics=10 alpha=0.1"


def test_nombres_largos_se_abrevian_y_si_no_entran_es_un_error():
    combinaciones = grilla.expandir({"min_cluster_size": [5, 10], "n_neighbors": [15]})
    nombres, _ = grilla.nombrar("x" * 70, combinaciones, ["min_cluster_size", "n_neighbors"])
    assert all(len(n) <= grilla.MAX_NOMBRE for n in nombres) and "mcs=5" in nombres[0]
    _, error = grilla.nombrar("x" * 120, combinaciones, ["min_cluster_size"])
    assert "acortá" in error


def test_agrupar_tareas_por_grilla_y_slug():
    runs = [{"id_r": 3, "params_r": {"grilla": "lda k"}}, {"id_r": 2, "params_r": None},
            {"id_r": 1, "params_r": {"grilla": "lda k"}}]
    assert [r["id_r"] for r in grilla.agrupar(runs)["lda k"]] == [3, 1]
    assert grilla.slug("LDA: K y α!") == "lda-k-y" and grilla.slug("!!!") == "grilla"


# ── Cluster ──────────────────────────────────────────────────────────────────

def _comandos(pasos):
    return "\n".join(p.comando or "" for p in pasos)


def test_pasos_de_una_tarea_que_preprocesa_y_modela():
    pasos = cluster.armar_pasos(12, es_modelo=True, preprocesa=True, usuario="ana", carpeta="")
    assert pasos[0].descargas == [("run_12_mensajes.csv", "/runs/12/exportar/csv"),
                                  ("run_12_config.yaml", "/runs/12/exportar/yaml")]
    comandos = _comandos(pasos)
    assert "scp -P 10022 run_12_mensajes.csv ana@cluster.uy:proyect/input/" in comandos
    assert "ssh ana@login.cluster.uy" in comandos
    assert f"bash {cluster.LANZAR} 12" in comandos
    assert "run_12_procesado.csv" in comandos and "run_12_modelo.zip" in comandos
    importar = pasos[-1].importar
    assert [i[3] for i in importar] == ["/runs/12/importar", "/runs/12/importar/modelo"]
    assert importar[1][5] is not None  # el .zip espera al CSV


def test_pasos_de_una_inferencia_sin_preprocesar_con_el_modelo_en_la_pc():
    pasos = cluster.armar_pasos(20, es_modelo=True, preprocesa=False, usuario="ana", carpeta=r"E:\Descargas",
                                entrenamiento=7, modelo_a_subir=("modelo_3.pkl", 3))
    assert ("run_20_textos.csv", "/runs/20/exportar/textos") in pasos[0].descargas
    assert ("modelo_3.pkl", "/model-instances/3/modelo-entrenado") in pasos[0].descargas
    comandos = _comandos(pasos)
    assert r'"E:\Descargas\run_20_textos.csv"' in comandos
    assert r'"E:\Descargas\modelo_3.pkl"' in comandos
    assert [i[3] for i in pasos[-1].importar] == ["/runs/20/importar/modelo"]


def test_con_el_csv_ya_importado_queda_solo_el_zip():
    pasos = cluster.armar_pasos(5, es_modelo=True, preprocesa=True, usuario="ana", carpeta="", csv_importado=True)
    importar = pasos[-1].importar
    assert [i[0] for i in importar] == ["modelo"] and importar[0][5] is None


def test_espera_en_cluster():
    assert cluster.espera_en_cluster({"params_r": {"cluster": True}, "status_r": "INTERRUPTED"})
    assert not cluster.espera_en_cluster({"params_r": {"cluster": True}, "status_r": "FINISHED"})
    assert not cluster.espera_en_cluster({"params_r": None, "status_r": "INTERRUPTED"})


# ── Fuentes, idioma y formato ────────────────────────────────────────────────

REDES = [{"red": "Reddit", "foros": [{"id_f": 1, "nombre": "r/uruguay"}, {"id_f": 2, "nombre": "r/montevideo"}]},
         {"red": "Youtube", "foros": [{"id_f": 3, "nombre": "canal"}]}]


def test_fuentes_de_un_run():
    assert fuentes.fuentes_de_params({}, REDES) is None
    assert fuentes.texto_fuentes(None) == "todas"
    armadas = fuentes.fuentes_de_params({"foros": [1, 99]}, REDES)
    assert armadas == [{"name_sm": "Reddit", "forums": ["r/uruguay"], "total": 2},
                       {"name_sm": "Youtube", "forums": [], "total": 1}]
    texto = fuentes.texto_fuentes(armadas)
    assert "Reddit" in texto and "1 de 2" in texto and fuentes.SIMBOLO[fuentes.NINGUNO] in texto


@pytest.mark.parametrize("incluidos, total, estado", [(0, 3, "ninguno"), (3, 3, "todos"), (1, 3, "algunos")])
def test_estado_de_red(incluidos, total, estado):
    assert fuentes.estado_de_red(incluidos, total) == estado


def test_params_de_probabilidad_y_formato_de_corrida():
    assert idioma.params_de_probabilidad((0.0, 1.0)) == {}
    assert idioma.params_de_probabilidad((0.7, 1.0)) == {"prob_min": 0.7, "prob_max": 1.0}
    assert ui.formatear_corrida("schedule_1_20260824_030000") == "24/08/2026 03:00:00"
    assert ui.formatear_corrida("otra_cosa") == "otra_cosa"
    assert ui.badge_md(None) == ":gray-badge[sin calcular]"
    assert ui.badge_md("READY") == ":blue-badge[en cola]"
    assert ui.badge_md("OTRO") == ":gray-badge[otro]"


def test_cantidades_con_punto_de_miles():
    assert ui.numero(14832748) == "14.832.748"
    assert ui.numero(0.563) == "0.563"                   # una métrica sigue con su punto decimal
    assert ui.celda_miles(1500.0) == "1.500"
    assert ui.celda_miles(None) == "" and ui.celda_miles(float("nan")) == ""


def test_valores_de_parametros_para_leer():
    assert ui.value_text(True) == "sí" and ui.value_text(False) == "no"
    assert ui.value_text(["es", "pt"]) == "es, pt"
    assert ui.value_text(10) == "10"


def test_cada_red_tiene_su_color_y_las_demas_uno_de_reserva():
    assert colores.color_red("Reddit") == colores.color_red("  reddit ") == "#D9824A"
    reserva = [colores.color_red("desconocida", i) for i in range(5)]
    assert reserva[0] != reserva[1] and reserva[4] == reserva[0]   # la reserva da la vuelta
    assert colores.TOPIC_COLOR not in reserva


def test_flujo_y_fichas_de_parametros():
    from streamlit.testing.v1 import AppTest

    def pagina():
        from components.ui import flujo, param_chips
        flujo([{"numero": 1, "nombre": "uno", "detalle": "v1"}, {"numero": 2, "nombre": "dos"}], "prueba")
        param_chips({"k": 10, "lista": ["a", "b"], "fuera": 1}, skip=frozenset({"fuera"}), color="blue",
                    schema={"properties": {"k": {"title": "Temas", "description": "Cuántos"}}})
        param_chips({})

    at = AppTest.from_function(pagina).run()
    assert not at.exception
    textos = [m.value for m in at.markdown]
    # Un paso por tarjeta y una flecha entre cada par, no después del último.
    assert ":orange-badge[1] **uno**  \n:gray[v1]" in textos and ":orange-badge[2] **dos**" in textos
    assert textos.count(":orange[:material/arrow_forward:]") == 1
    # La ficha usa el título del schema y lo saltado no aparece.
    assert ":gray[Temas]  \n:blue[**10**]" in textos and ":gray[lista]  \n:blue[**a, b**]" in textos
    assert not any("fuera" in t for t in textos)
    assert "Sin parámetros." in [c.value for c in at.caption]


# ── El TAR de resultados de una grilla ───────────────────────────────────────

def _tar(*miembros):
    """Un TAR en memoria: cada miembro es `(nombre, bytes)`, o un `TarInfo` ya armado."""
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w") as tf:
        for miembro in miembros:
            if isinstance(miembro, tarfile.TarInfo):
                tf.addfile(miembro)
            else:
                info = tarfile.TarInfo(miembro[0])
                info.size = len(miembro[1])
                tf.addfile(info, io.BytesIO(miembro[1]))
    return buffer.getvalue()


def test_los_zips_del_tar_se_leen_sin_extraer():
    carpeta = tarfile.TarInfo("resultados")
    carpeta.type = tarfile.DIRTYPE
    enlace = tarfile.TarInfo("run_9_modelo.zip")
    enlace.type, enlace.linkname = tarfile.SYMTYPE, "/etc/passwd"
    zips, avisos = grilla.zips_de_tar(_tar(
        carpeta, ("resultados/run_1_modelo.zip", b"uno"), ("run_2_modelo.zip", b"dos"),
        ("otra/run_1_modelo.zip", b"repetido"), ("leeme.txt", b"x"), enlace))
    assert zips == [("run_1_modelo.zip", b"uno"), ("run_2_modelo.zip", b"dos")]   # vale el primero
    assert avisos == [
        "`otra/run_1_modelo.zip`: `run_1_modelo.zip` está repetido en el TAR, vale el primero.",
        "`leeme.txt`: el nombre no es `run_<id>_modelo.zip`, se saltea.",
        "`run_9_modelo.zip`: no es un archivo común, se saltea.",   # un enlace no se sigue
    ]


def test_un_tar_vacio_o_roto_lo_dice():
    assert grilla.zips_de_tar(_tar()) == ([], ["El TAR está vacío."])
    zips, avisos = grilla.zips_de_tar(b"no es un tar")
    assert zips == [] and "No se pudo leer el archivo como TAR" in avisos[0]


# ── Llamadas a la API ────────────────────────────────────────────────────────

@pytest.mark.api
def test_fetch_contra_la_api_de_prueba():
    datos, error = api.fetch("/health")
    assert error is None and datos["status"] == "ok"
    assert api.fetch("/runs/999999") == (None, "Error 404: Run 999999 no encontrado")
    assert api.fetch_silencioso("/runs/999999/log") == (None, None)


@pytest.mark.api
def test_un_422_se_muestra_legible():
    _, error = api.fetch("/scheduler/jobs", method="POST",
                         payload={"id_sm": 3, "service_s": "x", "window_start_time_s": "23:30:00"})
    assert error.startswith("Error 422: ") and "{" not in error and "Value error" not in error


@pytest.mark.parametrize("excepcion, mensaje", [
    (requests.exceptions.ConnectionError, "No se puede conectar"),
    (requests.exceptions.Timeout, "no respondió"),
])
def test_fetch_no_lanza_si_la_red_falla(monkeypatch, excepcion, mensaje):
    def falla(*args, **kwargs):
        raise excepcion()
    monkeypatch.setattr(requests, "get", falla)
    datos, error = api.fetch("/health")
    assert datos is None and mensaje in error


def test_metodo_no_soportado():
    assert api.fetch("/health", method="OPTIONS") == (None, "Método HTTP no soportado: OPTIONS")
