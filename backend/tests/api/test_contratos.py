"""Los contratos de la API contra sus referencias guardadas (`tests/referencias/`).

Los demás tests de la API miran lo que le importa a cada caso: un código, una suma,
un mensaje. Estos miran la respuesta entera, para que un campo que cambia de nombre,
de tipo o de valor no pase sin que nada falle:

- el esquema OpenAPI, que tiene cada ruta con sus parámetros y sus códigos;
- los valores de lo que sólo depende del corpus del 2019 (conteos y estadísticas);
- los catálogos que cargan los README;
- la forma (claves y tipos) de cada endpoint de lectura que depende de los runs.

Cómo se comparan y cómo se regeneran: `tests/contratos.py`.
"""

import json

import pytest

from conftest import PARAMS_LDA, nombre_unico
from contratos import comparar_forma, comparar_valor

pytestmark = [pytest.mark.db, pytest.mark.referencias]

# JSON libre, que no tiene una forma fija: se mira sólo que siga siendo un objeto.
LIBRES = {"params_r", "params_mi", "params_mdl", "params_p"}
# Marzo de 2019: un mes entero del corpus, que no cambia.
MARZO = {"fecha_inicio": "2019-03-01", "fecha_fin": "2019-03-31"}


def _get(client, ruta, **params):
    respuesta = client.get(ruta, params=params)
    assert respuesta.status_code == 200, (ruta, respuesta.text)
    return respuesta.json()


# ── El esquema ───────────────────────────────────────────────────────────────

def test_el_esquema_openapi_no_cambio(client):
    """Cada ruta con su método, sus parámetros, el cuerpo que espera y sus códigos."""
    comparar_valor("openapi", _get(client, "/openapi.json"))


# ── Lo que sólo depende del corpus ───────────────────────────────────────────

@pytest.fixture(scope="module")
def redes(client):
    return sorted(r["id_sm"] for r in _get(client, "/social-media"))


@pytest.fixture(scope="module")
def foros(client):
    """Los dos foros con más mensajes en marzo, como `(id_f, id_sm)`: sale del corpus,
    así que son siempre los mismos."""
    en_marzo = {(f["id_f"], f["id_sm"]): _get(client, "/mensajes/conteo", **MARZO, foros=[f["id_f"]])["cantidad"]
                for f in _get(client, "/collection/foros")}
    return sorted(en_marzo, key=lambda foro: (-en_marzo[foro], foro))[:2]


def test_los_conteos_del_corpus_no_cambiaron(client, snapshot_2019, redes, foros):
    def conteo(**params):
        return _get(client, "/mensajes/conteo", **params)["cantidad"]

    sin_detectar = _get(client, "/mensajes/idiomas")["sin_detectar"]
    comparar_valor("corpus_conteos", {
        "snapshot": conteo(id_ss=snapshot_2019.id_ss),
        "marzo": conteo(**MARZO),
        "marzo_en_el_snapshot": conteo(**MARZO, id_ss=snapshot_2019.id_ss),
        "primer_dia_de_marzo": conteo(fecha_inicio="2019-03-01", fecha_fin="2019-03-01"),
        "ultimo_dia_de_marzo": conteo(fecha_inicio="2019-03-31", fecha_fin="2019-03-31"),
        "desde_marzo": conteo(fecha_inicio="2019-03-01"),
        "hasta_marzo": conteo(fecha_fin="2019-03-31"),
        "marzo_por_red": {str(id_sm): conteo(**MARZO, id_sm=id_sm) for id_sm in redes},
        "marzo_en_espanol": conteo(**MARZO, idiomas=["es"]),
        "marzo_en_espanol_o_portugues": conteo(**MARZO, idiomas=["es", "pt"]),
        "marzo_sin_detectar": conteo(**MARZO, idiomas=[sin_detectar]),
        "marzo_en_espanol_o_sin_detectar": conteo(**MARZO, idiomas=["es", sin_detectar]),
        "marzo_confianza_desde_0_9": conteo(**MARZO, prob_min=0.9),
        "marzo_confianza_hasta_0_5": conteo(**MARZO, prob_max=0.5),
        "marzo_confianza_entre_0_5_y_0_9": conteo(**MARZO, prob_min=0.5, prob_max=0.9),
        "marzo_espanol_dudoso": conteo(**MARZO, idiomas=["es"], prob_min=0.5, prob_max=0.7),
        "marzo_en_el_foro_mas_grande": conteo(**MARZO, foros=[foros[0][0]]),
        "marzo_en_los_dos_foros_mas_grandes": conteo(**MARZO, foros=[f for f, _ in foros]),
        "marzo_en_un_foro_y_su_red": conteo(**MARZO, foros=[foros[0][0]], id_sm=foros[0][1]),
        "marzo_en_un_foro_y_otra_red": conteo(
            **MARZO, foros=[foros[0][0]], id_sm=next(r for r in redes if r != foros[0][1])),
        "marzo_todo_junto": conteo(**MARZO, id_ss=snapshot_2019.id_ss, idiomas=["es"], prob_min=0.8,
                                   foros=[f for f, _ in foros]),
    })


def _de_mayor_a_menor(filas, nombre):
    """Las filas de una estadística, comprobando que vengan de mayor a menor cantidad
    y dejando en un orden fijo las que empatan: entre ellas la base no garantiza
    ninguno, y cambia de una consulta a la otra."""
    cantidades = [f["cantidad"] for f in filas]
    assert cantidades == sorted(cantidades, reverse=True), cantidades
    return sorted(filas, key=lambda f: (-f["cantidad"], f[nombre]))


def test_las_estadisticas_del_corpus_no_cambiaron(client, redes):
    def por(que, **params):
        filas = _get(client, f"/mensajes/estadisticas/{que}", **params)
        nombre = {"por-red-social": "red_social", "por-foro": "foro", "por-idioma": "idioma"}.get(que)
        return _de_mayor_a_menor(filas, nombre) if nombre else filas

    comparar_valor("corpus_estadisticas", {
        "idiomas": _get(client, "/mensajes/idiomas"),
        "por_anio": por("por-anio"),
        "por_anio_en_marzo_por_red": {str(id_sm): por("por-anio", id_sm=id_sm, **MARZO) for id_sm in redes},
        "por_red_social": por("por-red-social"),
        "por_red_social_en_marzo": por("por-red-social", **MARZO),
        "por_foro_en_marzo": {str(id_sm): por("por-foro", id_sm=id_sm, **MARZO) for id_sm in redes},
        "por_idioma_en_marzo": por("por-idioma", **MARZO),
        "por_idioma_en_marzo_primera_red": por("por-idioma", id_sm=redes[0], **MARZO),
        "por_idioma_en_marzo_confiable": por("por-idioma", prob_min=0.9, **MARZO),
        "distribucion_en_marzo": por("distribucion-probabilidad", **MARZO),
        "distribucion_en_marzo_espanol": por("distribucion-probabilidad", idiomas=["es"], **MARZO),
        "distribucion_en_marzo_primera_red": por("distribucion-probabilidad", id_sm=redes[0], **MARZO),
    })


def test_el_corpus_cargado_no_cambio(client, snapshot_2019):
    resumen = _get(client, "/resumen")
    snapshot = next(s for s in _get(client, "/snapshots") if s["id_ss"] == snapshot_2019.id_ss)
    comparar_valor("corpus_cargado", {
        # `dynamic_topics` y `thread` cambian con lo que crean los tests.
        "resumen": {k: resumen[k] for k in ("messages", "forum", "messages_without_language")},
        "redes": _get(client, "/social-media"),
        "snapshot_2019": snapshot,
        "foros": [{k: f[k] for k in ("id_f", "id_sm", "red", "nombre", "external_id_f")}
                  for f in sorted(_get(client, "/collection/foros"), key=lambda f: f["id_f"])],
    })


# ── Los catálogos ────────────────────────────────────────────────────────────

def _catalogo(filas, clave, campos):
    """Las filas por su clave, con los campos que no dependen de cuándo se cargaron."""
    return {" · ".join(str(f[c]) for c in clave): {c: f[c] for c in campos} for f in filas}


def test_los_catalogos_no_cambiaron(client):
    """Lo que cargan las consultas de los README. Otros tests crean y borran modelos
    y módulos, así que se compara cada fila de la referencia, no la lista entera."""
    actuales = {
        "modelos": _catalogo(_get(client, "/models"), ("name_mdl",), ("desc_mdl", "params_mdl", "trainable_mdl")),
        "metodos_de_evaluacion": _catalogo(_get(client, "/evaluation-methods"), ("name_em",), ("desc_em",)),
        # Un mismo módulo está una vez por versión.
        "modulos_de_preprocesamiento": _catalogo(
            _get(client, "/preprocessing/modules"), ("name_p", "version_p"), ("desc_p",)),
    }
    from contratos import ACTUALIZAR, _leer

    if ACTUALIZAR:
        return comparar_valor("catalogos", actuales)
    referencia = _leer("catalogos")
    recortados = {catalogo: {nombre: fila for nombre, fila in filas.items() if nombre in referencia[catalogo]}
                  for catalogo, filas in actuales.items()}
    comparar_valor("catalogos", recortados)


# ── La forma de lo que depende de los runs ───────────────────────────────────

@pytest.fixture(scope="module")
def serie(client, snapshot_2019, pipeline_limpieza, id_modelo_lda):
    """Una serie de una ventana, para que /evolucion/series tenga qué listar."""
    nombre = nombre_unico("Contrato")
    respuesta = client.post("/evolucion/series", json={
        "inicio": "2019-03-01", "fin": "2019-03-12", "largo": 6, "superposicion": 3, "nombre": nombre,
        "id_mdl": id_modelo_lda, "params_mi": PARAMS_LDA, "id_pp": pipeline_limpieza,
        "id_ss": snapshot_2019.id_ss, "cluster": True, "solo_primera": True})
    assert respuesta.status_code == 201, respuesta.text
    yield nombre
    for tarea in respuesta.json()["tareas"]:
        id_mi = client.get(f"/runs/{tarea['id_r']}").json()["id_mi"]
        assert client.delete(f"/runs/{tarea['id_r']}").status_code == 200
        assert client.delete(f"/model-instances/{id_mi}").status_code == 200


@pytest.fixture(scope="module")
def job(client):
    id_sm = next(r["id_sm"] for r in client.get("/social-media").json() if r["name_sm"] == "Reddit")
    respuesta = client.post("/scheduler/jobs", json={"id_sm": id_sm, "service_s": nombre_unico("contrato"),
                                                     "enabled_s": False, "window_start_time_s": "04:00:00"})
    assert respuesta.status_code == 201, respuesta.text
    yield respuesta.json()["id_schedule"]
    client.delete(f"/scheduler/jobs/{respuesta.json()['id_schedule']}")


@pytest.fixture(scope="module")
def importado(client, run_terminado):
    """La ficha de `run_terminado`, importada como si fuera de otra persona."""
    ficha = client.get(f"/runs/{run_terminado['id_r']}/exportar/ficha").json()
    ajena = {**ficha, "author": "otra persona", "run": {**ficha["run"], "id_r": 999_000_077}}
    respuesta = client.post("/runs-importados", files={"archivo": ("f.json", json.dumps(ajena).encode())})
    assert respuesta.status_code in (200, 201), respuesta.text
    yield respuesta.json()
    client.delete(f"/runs-importados/{respuesta.json()['id_ir']}")


@pytest.mark.lento
def test_la_forma_de_un_run(client, run_terminado, otro_run):
    id_r = run_terminado["id_r"]
    comparar_forma("forma_runs", {
        "listado": _get(client, "/runs"),
        "detalle": _get(client, f"/runs/{id_r}"),
        "cobertura": _get(client, f"/runs/{id_r}/cobertura"),
        "progreso": _get(client, f"/runs/{id_r}/progress"),
        "log": _get(client, f"/runs/{id_r}/log"),
    }, opacos=LIBRES | {"lineas"})      # cada evento del log tiene sus propios campos


@pytest.mark.lento
def test_la_forma_de_las_evaluaciones(client, run_terminado):
    """El resultado de cada método tiene su propia forma: es lo que lee cada gráfico."""
    evaluaciones = _get(client, f"/runs/{run_terminado['id_r']}/evaluations")
    comparar_forma("forma_evaluaciones", {
        "de_un_run": {ev["name_em"]: ev for ev in evaluaciones},
        "de_todos": _get(client, "/evaluations"),
        "metodos": _get(client, "/evaluation-methods"),
    })


@pytest.mark.lento
def test_la_forma_de_los_topicos_de_un_run(client, run_terminado):
    id_r = run_terminado["id_r"]
    relaciones = _get(client, f"/runs/{id_r}/topicos/relaciones")
    comparar_forma("forma_topicos", {
        "relaciones": relaciones,
        "por_dia": _get(client, f"/runs/{id_r}/topicos/por-dia"),
        "mensajes": _get(client, f"/runs/{id_r}/topicos/{relaciones['topicos'][0]['id_dt']}/mensajes", n=5),
    })


@pytest.mark.lento
def test_la_forma_de_la_ficha_y_de_un_run_importado(client, run_terminado, importado):
    opacos = LIBRES | {"results_ev"}      # la forma de los resultados está en forma_evaluaciones
    comparar_forma("forma_fichas", {
        "ficha": _get(client, f"/runs/{run_terminado['id_r']}/exportar/ficha"),
        "al_importar": importado,
        "importados": _get(client, "/runs-importados"),
        "importado": _get(client, f"/runs-importados/{importado['id_ir']}"),
        "evaluaciones_del_importado": _get(client, f"/runs-importados/{importado['id_ir']}/evaluations"),
    }, opacos=opacos)


@pytest.mark.lento
def test_la_forma_de_la_evolucion(client, run_terminado, otro_run, serie):
    analisis = client.post("/evolucion/analizar", json={"runs": [run_terminado["id_r"], otro_run]})
    assert analisis.status_code == 200, analisis.text
    vista = client.post("/evolucion/series/vista-previa", json={
        "inicio": "2019-03-01", "fin": "2019-03-12", "largo": 6, "superposicion": 3})
    comparar_forma("forma_evolucion", {
        "series": [s for s in _get(client, "/evolucion/series") if s["nombre"] == serie],
        "vista_previa": vista.json(),
        "analisis": analisis.json(),
    }, opacos=LIBRES | {"redes", "foros"})    # `redes` y `foros` van indexados por nombre


@pytest.mark.lento
def test_la_forma_de_modelos_y_pipelines(client, run_terminado):
    id_pp = run_terminado["id_pp"]
    prompts = _get(client, "/prompts")
    comparar_forma("forma_modelos_y_pipelines", {
        "modelos": _get(client, "/models"),
        "instancias": _get(client, "/model-instances"),
        "prompts": prompts,
        "prompt": _get(client, f"/prompts/{prompts[0]['id']}") if prompts else None,
        "variables_de_prompt": _get(client, "/prompt-variables"),
        "modulos": _get(client, "/preprocessing/modules"),
        "pipelines": _get(client, "/preprocessing/pipelines"),
        "pipeline": _get(client, f"/preprocessing/pipelines/{id_pp}"),
        "cobertura_de_pipelines": _get(client, "/preprocessing/coverage"),
        "sandbox_conteo": _get(client, "/preprocessing/sandbox/conteo", id_pp=id_pp),
        "sandbox_muestreo": _get(client, "/preprocessing/sandbox/muestreo", id_pp=id_pp, cantidad=3),
    }, opacos=LIBRES)


def test_la_forma_de_la_recoleccion_y_del_corpus(client, snapshot_2019, job):
    comparar_forma("forma_recoleccion_y_corpus", {
        "salud": _get(client, "/health"),
        "resumen": _get(client, "/resumen"),
        "redes": _get(client, "/social-media"),
        "snapshots": _get(client, "/snapshots"),
        "jobs": _get(client, "/scheduler/jobs"),
        "job": _get(client, f"/scheduler/jobs/{job}"),
        "logs_del_job": _get(client, f"/scheduler/jobs/{job}/logs"),
        "solapamientos": _get(client, "/scheduler/solapamientos"),
        "logs_huerfanos": _get(client, "/scheduler/logs/huerfanos"),
        "config": _get(client, "/collection/config"),
        "cobertura": _get(client, "/collection/cobertura"),
        "foros": _get(client, "/collection/foros"),
        "muestreo": _get(client, "/mensajes/muestreo", id_ss=snapshot_2019.id_ss, cantidad=5),
        "idiomas": _get(client, "/mensajes/idiomas"),
        "distribucion": _get(client, "/mensajes/estadisticas/distribucion-probabilidad",
                             fecha_inicio="2019-03-01", fecha_fin="2019-03-01"),
    })
