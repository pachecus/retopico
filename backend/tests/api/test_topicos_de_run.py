"""Los tópicos de un run leídos por la API: con qué hilos se relacionan, cuántos
mensajes tuvieron por día y cuáles son. Todo sobre `run_terminado`, el run de LDA
que corre el orquestador de verdad sobre un foro en un día del 2019.
"""

import pytest

pytestmark = [pytest.mark.db, pytest.mark.lento]

CAMPOS_DE_TOPICO = {"id_dt", "name_dt", "keywords_dt", "is_outlier_dt"}
CAMPOS_DE_MENSAJE = {"id_m", "fecha", "mensaje", "mensaje_limpio", "probabilidad", "red_social", "foro", "hilo"}


@pytest.fixture(scope="module")
def asignaciones(run_terminado, engine):
    """`{id_m: id_dt}` del run, leído directo de la base: contra esto se compara la API."""
    from lib.db_manager import crud
    from lib.db_manager.database import SessionLocal

    with SessionLocal() as sesion:
        return crud.topic_assignments(sesion, run_terminado["id_r"])


@pytest.fixture(scope="module")
def por_topico(asignaciones):
    """`{id_dt: {id_m, ...}}`."""
    grupos = {}
    for id_m, id_dt in asignaciones.items():
        grupos.setdefault(id_dt, set()).add(id_m)
    return grupos


@pytest.fixture(scope="module")
def mayor(por_topico):
    """El tópico con más mensajes: `(id_dt, sus id_m)`."""
    id_dt = max(por_topico, key=lambda k: len(por_topico[k]))
    return id_dt, por_topico[id_dt]


def _mensajes(client, id_r, id_dt, **params):
    return client.get(f"/runs/{id_r}/topicos/{id_dt}/mensajes", params=params)


# ── Relaciones ───────────────────────────────────────────────────────────────

def test_las_relaciones_traen_los_topicos_del_run_con_sus_palabras(client, run_terminado, por_topico):
    cuerpo = client.get(f"/runs/{run_terminado['id_r']}/topicos/relaciones").json()
    assert set(cuerpo) == {"topicos", "hilos", "pares"}
    assert all(set(t) == CAMPOS_DE_TOPICO for t in cuerpo["topicos"])
    assert {t["id_dt"] for t in cuerpo["topicos"]} >= set(por_topico)
    # `keywords_dt` es `[[palabra, peso], ...]`: de ahí saca la similitud el mapa.
    for topico in cuerpo["topicos"]:
        assert all(isinstance(p, str) and isinstance(w, (int, float)) for p, w in topico["keywords_dt"])
        assert isinstance(topico["is_outlier_dt"], bool)


def test_los_hilos_de_cada_topico_y_los_que_comparte_cada_par(client, run_terminado, por_topico):
    cuerpo = client.get(f"/runs/{run_terminado['id_r']}/topicos/relaciones").json()
    # Las claves de `hilos` son id_dt, que en JSON viajan como texto.
    hilos = {int(id_dt): n for id_dt, n in cuerpo["hilos"].items()}
    assert set(hilos) == set(por_topico)
    # Un tópico no puede estar en más hilos que mensajes tiene.
    assert all(1 <= hilos[id_dt] <= len(por_topico[id_dt]) for id_dt in hilos)
    for par in cuerpo["pares"]:
        assert set(par) == {"a", "b", "hilos"}
        assert par["a"] < par["b"]                      # cada par una sola vez
        assert 1 <= par["hilos"] <= min(hilos[par["a"]], hilos[par["b"]])
    assert len({(p["a"], p["b"]) for p in cuerpo["pares"]}) == len(cuerpo["pares"])


def test_los_hilos_compartidos_coinciden_con_los_mensajes(client, run_terminado, asignaciones, engine):
    """La cuenta, hecha a mano: dos tópicos comparten un hilo si los dos tienen un mensaje en él."""
    from itertools import combinations

    from lib.db_manager import crud
    from lib.db_manager.database import SessionLocal

    with SessionLocal() as sesion:
        hilo_de = crud.hilos_de_mensajes(sesion, list(asignaciones))
    topicos_del_hilo = {}
    for id_m, id_dt in asignaciones.items():
        topicos_del_hilo.setdefault(hilo_de[id_m], set()).add(id_dt)
    hilos, pares = {}, {}
    for topicos in topicos_del_hilo.values():
        for id_dt in topicos:
            hilos[id_dt] = hilos.get(id_dt, 0) + 1
        for a, b in combinations(sorted(topicos), 2):
            pares[(a, b)] = pares.get((a, b), 0) + 1

    cuerpo = client.get(f"/runs/{run_terminado['id_r']}/topicos/relaciones").json()
    assert {int(k): v for k, v in cuerpo["hilos"].items()} == hilos
    assert {(p["a"], p["b"]): p["hilos"] for p in cuerpo["pares"]} == pares


# ── Por día ──────────────────────────────────────────────────────────────────

def test_por_dia_cuenta_los_mensajes_de_cada_topico(client, run_terminado, por_topico):
    cuerpo = client.get(f"/runs/{run_terminado['id_r']}/topicos/por-dia").json()
    assert set(cuerpo) == {"topicos", "filas"}
    assert all(set(t) == CAMPOS_DE_TOPICO for t in cuerpo["topicos"])
    assert all(set(f) == {"id_dt", "dia", "messages"} for f in cuerpo["filas"])
    # El run es de un solo día: una fila por tópico, con todos sus mensajes.
    assert {f["dia"] for f in cuerpo["filas"]} == {run_terminado["fecha"]}
    assert {f["id_dt"]: f["messages"] for f in cuerpo["filas"]} == {k: len(v) for k, v in por_topico.items()}


# ── Mensajes de un tópico ────────────────────────────────────────────────────

def test_los_mensajes_de_un_topico_traen_su_contexto_y_el_total(client, run_terminado, mayor):
    id_dt, ids = mayor
    cuerpo = _mensajes(client, run_terminado["id_r"], id_dt).json()
    assert set(cuerpo) == {"total", "mensajes"}
    assert cuerpo["total"] == len(ids)                  # el total es del tópico, no de lo devuelto
    assert len(cuerpo["mensajes"]) == min(20, len(ids))     # 20 por defecto
    for fila in cuerpo["mensajes"]:
        assert set(fila) == CAMPOS_DE_MENSAJE
        assert fila["id_m"] in ids
        assert fila["fecha"].startswith(run_terminado["fecha"])
        # El texto limpio es el del pipeline del run: lo que vio el modelo.
        assert fila["mensaje_limpio"]
        assert 0 <= fila["probabilidad"] <= 1


def test_n_acota_cuantos_mensajes_vuelven(client, run_terminado, mayor):
    id_dt, ids = mayor
    cuerpo = _mensajes(client, run_terminado["id_r"], id_dt, n=3).json()
    assert len(cuerpo["mensajes"]) == min(3, len(ids)) and cuerpo["total"] == len(ids)


def test_por_probabilidad_van_los_mas_tipicos_primero(client, run_terminado, mayor):
    id_dt, ids = mayor
    filas = _mensajes(client, run_terminado["id_r"], id_dt, n=len(ids), orden="probabilidad").json()["mensajes"]
    assert {f["id_m"] for f in filas} == ids
    # Por score descendente y, a igual score, por id: el orden es siempre el mismo.
    assert [(-f["probabilidad"], f["id_m"]) for f in filas] == sorted((-f["probabilidad"], f["id_m"]) for f in filas)


def test_recientes_van_del_ultimo_al_primero(client, run_terminado, mayor):
    id_dt, ids = mayor
    filas = _mensajes(client, run_terminado["id_r"], id_dt, n=len(ids), orden="recientes").json()["mensajes"]
    assert {f["id_m"] for f in filas} == ids
    assert [f["fecha"] for f in filas] == sorted((f["fecha"] for f in filas), reverse=True)


def test_al_azar_devuelve_mensajes_del_topico(client, run_terminado, mayor):
    id_dt, ids = mayor
    todos = _mensajes(client, run_terminado["id_r"], id_dt, n=len(ids), orden="azar").json()
    assert {f["id_m"] for f in todos["mensajes"]} == ids and todos["total"] == len(ids)
    algunos = _mensajes(client, run_terminado["id_r"], id_dt, n=2, orden="azar").json()["mensajes"]
    assert len(algunos) == min(2, len(ids)) and {f["id_m"] for f in algunos} <= ids


def test_el_rango_de_fechas_incluye_los_dos_dias_y_acota_el_total(client, run_terminado, mayor):
    id_dt, ids = mayor
    dia = run_terminado["fecha"]
    # El día del run entra entero, como primer y como último día.
    for rango in ({"desde": dia, "hasta": dia}, {"desde": dia}, {"hasta": dia}):
        cuerpo = _mensajes(client, run_terminado["id_r"], id_dt, n=len(ids), **rango).json()
        assert cuerpo["total"] == len(ids) and len(cuerpo["mensajes"]) == len(ids), rango
    # Fuera del día no hay nada, y el total es el del rango.
    for rango in ({"desde": "2019-03-02"}, {"hasta": "2019-02-28"}):
        assert _mensajes(client, run_terminado["id_r"], id_dt, **rango).json() == {"total": 0, "mensajes": []}, rango


@pytest.mark.parametrize("params", [
    {"desde": "2019-03-02", "hasta": "2019-03-01"},     # al revés
    {"orden": "alfabetico"},
    {"n": 0},
    {"n": 1_000_001},
    {"desde": "ayer"},
])
def test_los_parametros_invalidos_dan_422(client, run_terminado, mayor, params):
    assert _mensajes(client, run_terminado["id_r"], mayor[0], **params).status_code == 422


def test_las_fechas_al_reves_dicen_cual_es_cual(client, run_terminado, mayor):
    respuesta = _mensajes(client, run_terminado["id_r"], mayor[0], desde="2019-03-02", hasta="2019-03-01")
    assert respuesta.json()["detail"] == "`desde` (2019-03-02) es posterior a `hasta` (2019-03-01)"


def test_un_topico_que_no_es_del_run_da_404(client, run_terminado, mayor):
    respuesta = _mensajes(client, run_terminado["id_r"], 999_999_999)
    assert respuesta.status_code == 404
    assert respuesta.json()["detail"] == f"El tópico 999999999 no es del run {run_terminado['id_r']}"
    # Un tópico que existe, pedido por otro run: tampoco.
    assert _mensajes(client, 999_999, mayor[0]).status_code == 404


@pytest.mark.parametrize("ruta", ["relaciones", "por-dia"])
def test_los_topicos_de_un_run_inexistente_dan_404(client, ruta):
    respuesta = client.get(f"/runs/999999/topicos/{ruta}")
    assert respuesta.status_code == 404 and respuesta.json()["detail"] == "Run 999999 no encontrado"


def test_un_run_sin_topicos_no_tiene_relaciones_ni_dias(client, pipeline_limpieza):
    id_r = client.post("/runs", json={"id_pp": pipeline_limpieza, "desc_r": "Sin tópicos"}).json()["id_r"]
    try:
        assert client.get(f"/runs/{id_r}/topicos/relaciones").json() == {"topicos": [], "hilos": {}, "pares": []}
        assert client.get(f"/runs/{id_r}/topicos/por-dia").json() == {"topicos": [], "filas": []}
    finally:
        client.post(f"/runs/{id_r}/interrupt")
        client.delete(f"/runs/{id_r}")
