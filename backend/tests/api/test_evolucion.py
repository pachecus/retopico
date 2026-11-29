"""Endpoints de /evolucion: armar una serie (vista previa y creación de sus tareas),
listarlas y analizar los runs de una.

Las series se crean para el cluster: sus tareas nacen fuera de la cola del
orquestador y, como no tienen resultados, se pueden borrar al terminar.
"""

import pytest

from conftest import PARAMS_LDA, nombre_unico, params_de_dia

pytestmark = pytest.mark.db

# Tres ventanas de 6 días que avanzan de a 3: 1 al 6, 4 al 9 y 7 al 12 de marzo.
PERIODO = {"inicio": "2019-03-01", "fin": "2019-03-12", "largo": 6, "superposicion": 3}
VENTANAS = [("2019-03-01", "2019-03-06"), ("2019-03-04", "2019-03-09"), ("2019-03-07", "2019-03-12")]


# ── Vista previa ─────────────────────────────────────────────────────────────

def test_la_vista_previa_da_las_ventanas_con_sus_mensajes(client, snapshot_2019):
    respuesta = client.post("/evolucion/series/vista-previa", json={**PERIODO, "id_ss": snapshot_2019.id_ss})
    assert respuesta.status_code == 200, respuesta.text
    cuerpo = respuesta.json()
    assert cuerpo["paso"] == 3 and cuerpo["cubre_hasta"] == "2019-03-12"
    assert [(v["ventana"], v["desde"], v["hasta"]) for v in cuerpo["ventanas"]] == [
        (n, desde, hasta) for n, (desde, hasta) in enumerate(VENTANAS, start=1)]
    # Los mensajes de cada ventana son los que cuenta /mensajes/conteo para ese rango.
    for ventana in cuerpo["ventanas"]:
        conteo = client.get("/mensajes/conteo", params={
            "fecha_inicio": ventana["desde"], "fecha_fin": ventana["hasta"], "id_ss": snapshot_2019.id_ss})
        assert ventana["mensajes"] == conteo.json()["cantidad"] > 0


def test_la_vista_previa_filtra_por_idioma(client, snapshot_2019):
    todo = client.post("/evolucion/series/vista-previa", json={**PERIODO, "id_ss": snapshot_2019.id_ss}).json()
    es = client.post("/evolucion/series/vista-previa",
                     json={**PERIODO, "id_ss": snapshot_2019.id_ss, "idiomas": ["es"]}).json()
    for completa, filtrada in zip(todo["ventanas"], es["ventanas"]):
        conteo = client.get("/mensajes/conteo", params={
            "fecha_inicio": filtrada["desde"], "fecha_fin": filtrada["hasta"], "id_ss": snapshot_2019.id_ss,
            "idiomas": ["es"]}).json()["cantidad"]
        assert filtrada["mensajes"] == conteo <= completa["mensajes"]


def test_la_vista_previa_usa_6_dias_con_3_de_superposicion_por_defecto(client):
    cuerpo = client.post("/evolucion/series/vista-previa", json={"inicio": "2019-03-01", "fin": "2019-03-12"}).json()
    assert cuerpo["paso"] == 3 and len(cuerpo["ventanas"]) == 3


def test_la_ultima_ventana_incompleta_no_entra(client):
    cuerpo = client.post("/evolucion/series/vista-previa", json={**PERIODO, "fin": "2019-03-14"}).json()
    assert len(cuerpo["ventanas"]) == 3 and cuerpo["cubre_hasta"] == "2019-03-12"


@pytest.mark.parametrize("cambios, motivo", [
    ({"superposicion": 6}, "La superposición tiene que ser menor que el largo de la ventana."),
    ({"fin": "2019-02-01"}, "La fecha de fin es anterior a la de inicio."),
])
def test_un_periodo_incoherente_da_422(client, cambios, motivo):
    respuesta = client.post("/evolucion/series/vista-previa", json={**PERIODO, **cambios})
    assert respuesta.status_code == 422
    assert motivo in respuesta.json()["detail"][0]["msg"]


@pytest.mark.parametrize("cambios", [{"largo": 0}, {"largo": 91}, {"superposicion": -1}, {"inicio": "ayer"}])
def test_un_valor_fuera_de_rango_da_422(client, cambios):
    assert client.post("/evolucion/series/vista-previa", json={**PERIODO, **cambios}).status_code == 422


def test_un_periodo_mas_corto_que_una_ventana_da_400(client):
    respuesta = client.post("/evolucion/series/vista-previa", json={**PERIODO, "fin": "2019-03-05"})
    assert respuesta.status_code == 400
    assert respuesta.json()["detail"] == "Del 2019-03-01 al 2019-03-05 hay 5 días: no entra ni una ventana de 6."


def test_mas_de_60_ventanas_da_400(client):
    respuesta = client.post("/evolucion/series/vista-previa", json={
        "inicio": "2019-01-01", "fin": "2019-03-02", "largo": 1, "superposicion": 0})
    assert respuesta.status_code == 400
    assert respuesta.json()["detail"].startswith("Salen 61 ventanas y el máximo es 60")
    # Con 60 justas sí.
    justo = client.post("/evolucion/series/vista-previa", json={
        "inicio": "2019-01-01", "fin": "2019-03-01", "largo": 1, "superposicion": 0})
    assert justo.status_code == 200 and len(justo.json()["ventanas"]) == 60


# ── Crear una serie ──────────────────────────────────────────────────────────

@pytest.fixture
def serie(client, snapshot_2019, pipeline_limpieza, id_modelo_lda):
    """El pedido de una serie nueva, para el cluster. Al terminar se borran sus
    tareas y sus instancias."""
    nombre = nombre_unico("Serie")
    pedido = {**PERIODO, "nombre": nombre, "id_mdl": id_modelo_lda, "params_mi": PARAMS_LDA,
              "id_pp": pipeline_limpieza, "id_ss": snapshot_2019.id_ss, "cluster": True}
    yield pedido
    slug = nombre.lower().replace("_", "-")
    for run in client.get("/runs").json():
        if ((run["params_r"] or {}).get("serie") or {}).get("nombre") == nombre:
            assert client.delete(f"/runs/{run['id_r']}").status_code == 200
    for instancia in client.get("/model-instances").json():
        if instancia["name_mi"].startswith(f"serie-{slug}-v"):
            assert client.delete(f"/model-instances/{instancia['id_mi']}").status_code == 200


def _crear(client, pedido, **cambios):
    return client.post("/evolucion/series", json={**pedido, **cambios})


def _runs_de(client, nombre):
    runs = [r for r in client.get("/runs").json() if ((r["params_r"] or {}).get("serie") or {}).get("nombre") == nombre]
    return sorted(runs, key=lambda r: r["params_r"]["serie"]["ventana"])


def test_crear_una_serie_da_una_instancia_y_una_tarea_por_ventana(client, serie):
    respuesta = _crear(client, serie)
    assert respuesta.status_code == 201, respuesta.text
    cuerpo = respuesta.json()
    assert (cuerpo["nombre"], cuerpo["ventanas"], cuerpo["creadas"], cuerpo["faltan"]) == (serie["nombre"], 3, 3, 0)
    assert [(t["ventana"], t["estado"]) for t in cuerpo["tareas"]] == [(1, "creada"), (2, "creada"), (3, "creada")]

    runs = _runs_de(client, serie["nombre"])
    assert [r["id_r"] for r in runs] == [t["id_r"] for t in cuerpo["tareas"]]
    slug = serie["nombre"].lower().replace("_", "-")
    for n, (run, (desde, hasta)) in enumerate(zip(runs, VENTANAS), start=1):
        # Cada tarea es un entrenamiento sobre su ventana, con una instancia propia.
        assert run["instancia"] == f"serie-{slug}-v{n:02d}" and run["modelo"] == "LDA"
        assert run["is_training_r"] is True and run["id_pp"] == serie["id_pp"] and run["id_ss"] == serie["id_ss"]
        assert (run["params_r"]["fecha_inicio"], run["params_r"]["fecha_fin"]) == (desde, hasta)
        assert run["desc_r"].startswith(f"Serie {serie['nombre']} · V{n:02d} · ") and run["desc_r"].endswith(" 2019 · LDA")
        # Para el cluster: nace fuera de la cola del orquestador.
        assert run["status_r"] == "INTERRUPTED" and run["params_r"]["cluster"] is True
        marca = run["params_r"]["serie"]
        assert (marca["ventana"], marca["ventanas"], marca["largo"], marca["superposicion"]) == (n, 3, 6, 3)
        assert marca["config"] == {
            "inicio": "2019-03-01", "fin": "2019-03-12", "largo": 6, "superposicion": 3,
            "id_mdl": serie["id_mdl"], "id_pp": serie["id_pp"], "id_ss": serie["id_ss"], "idiomas": [],
            "params_mi": PARAMS_LDA}
        assert "idiomas" not in run["params_r"]
    assert runs[0]["desc_r"] == f"Serie {serie['nombre']} · V01 · 1 mar al 6 mar 2019 · LDA"

    instancias = {i["name_mi"]: i for i in client.get("/model-instances").json()}
    assert all(instancias[r["instancia"]]["params_mi"] == PARAMS_LDA for r in runs)


def test_una_serie_sin_marcar_para_el_cluster_queda_en_la_cola(client, serie):
    cuerpo = _crear(client, serie, cluster=False, solo_primera=True).json()
    id_r = cuerpo["tareas"][0]["id_r"]
    run = client.get(f"/runs/{id_r}").json()
    assert run["status_r"] == "READY" and "cluster" not in run["params_r"]
    # Fuera de la cola antes de que la borre la fixture: READY no se borra.
    assert client.post(f"/runs/{id_r}/interrupt").status_code == 200


def test_los_idiomas_de_la_serie_van_a_cada_tarea(client, serie):
    assert _crear(client, serie, idiomas=["pt", "es"], solo_primera=True).status_code == 201
    run = _runs_de(client, serie["nombre"])[0]
    assert run["params_r"]["idiomas"] == ["pt", "es"]
    # En la configuración van ordenados: es lo que se compara entre dos llamadas.
    assert run["params_r"]["serie"]["config"]["idiomas"] == ["es", "pt"]


def test_se_puede_crear_la_primera_ventana_y_despues_el_resto(client, serie):
    primera = _crear(client, serie, solo_primera=True).json()
    assert (primera["creadas"], primera["faltan"], primera["ventanas"]) == (1, 2, 3)
    assert [(t["ventana"], t["estado"]) for t in primera["tareas"]] == [(1, "creada")]

    resto = _crear(client, serie).json()
    assert (resto["creadas"], resto["faltan"]) == (2, 0)
    assert [(t["ventana"], t["estado"]) for t in resto["tareas"]] == [(1, "ya existía"), (2, "creada"), (3, "creada")]
    assert resto["tareas"][0]["id_r"] == primera["tareas"][0]["id_r"]

    # Otra vez: no crea nada.
    otra = _crear(client, serie)
    assert otra.status_code == 201 and otra.json()["creadas"] == 0
    assert len(_runs_de(client, serie["nombre"])) == 3


def test_el_mismo_nombre_con_otra_configuracion_da_409(client, serie):
    assert _crear(client, serie, solo_primera=True).status_code == 201
    respuesta = _crear(client, serie, largo=5)
    assert respuesta.status_code == 409
    assert respuesta.json()["detail"].startswith(f"Ya hay una serie «{serie['nombre']}» con otra configuración")
    # El nombre se compara sin mayúsculas ni signos.
    assert _crear(client, serie, nombre=serie["nombre"].upper(), largo=5).status_code == 409
    assert len(_runs_de(client, serie["nombre"])) == 1


def test_una_instancia_con_ese_nombre_ya_entrenada_da_409(client, serie, dia_chico):
    slug = serie["nombre"].lower().replace("_", "-")
    id_mi = client.post("/model-instances", json={"id_mdl": serie["id_mdl"], "name_mi": f"serie-{slug}-v01",
                                                  "params_mi": PARAMS_LDA}).json()["id_mi"]
    id_r = client.post("/runs", json={"id_pp": serie["id_pp"], "id_mi": id_mi, "is_training_r": True,
                                      "for_cluster": True, "params_r": params_de_dia(dia_chico)}).json()["id_r"]
    try:
        respuesta = _crear(client, serie)
        assert respuesta.status_code == 409
        assert respuesta.json()["detail"] == (
            f"La instancia serie-{slug}-v01 ya tiene un entrenamiento que no es de esta serie.")
        assert _runs_de(client, serie["nombre"]) == []          # no quedó nada a medias
    finally:
        client.delete(f"/runs/{id_r}")


def test_una_serie_con_un_modelo_inexistente_da_404(client, serie):
    respuesta = _crear(client, serie, id_mdl=999999)
    assert respuesta.status_code == 404 and respuesta.json()["detail"] == "Modelo 999999 no encontrado"


def test_los_parametros_del_modelo_se_validan_contra_su_esquema(client, serie):
    respuesta = _crear(client, serie, params_mi={**PARAMS_LDA, "num_topics": "muchos"})
    assert respuesta.status_code == 400
    assert respuesta.json()["detail"].startswith("Error de validación en parámetros:")
    assert _runs_de(client, serie["nombre"]) == []


def test_una_serie_con_un_pipeline_inexistente_da_400_y_no_deja_instancias(client, serie):
    assert _crear(client, serie, id_pp=999999).status_code == 400
    slug = serie["nombre"].lower().replace("_", "-")
    assert not [i for i in client.get("/model-instances").json() if i["name_mi"].startswith(f"serie-{slug}-")]


@pytest.mark.parametrize("nombre", ["", "!!!", "   ", "x" * 41])
def test_un_nombre_de_serie_que_no_sirve_da_422(client, serie, nombre):
    assert _crear(client, serie, nombre=nombre).status_code == 422


def test_los_espacios_de_mas_en_el_nombre_se_sacan(client, serie):
    cuerpo = _crear(client, serie, nombre=f"  {serie['nombre']}  ", solo_primera=True).json()
    assert cuerpo["nombre"] == serie["nombre"]


# ── Listar las series ────────────────────────────────────────────────────────

def test_las_series_se_listan_con_sus_tareas_en_orden(client, serie):
    creada = _crear(client, serie).json()
    listada = next(s for s in client.get("/evolucion/series").json() if s["nombre"] == serie["nombre"])
    assert set(listada) == {"nombre", "ventanas_total", "largo", "superposicion", "config", "modelo", "cluster",
                            "tareas", "estados", "terminadas"}
    assert (listada["ventanas_total"], listada["largo"], listada["superposicion"]) == (3, 6, 3)
    assert (listada["modelo"], listada["cluster"]) == ("LDA", True)
    assert listada["estados"] == {"INTERRUPTED": 3} and listada["terminadas"] == 0
    assert listada["config"]["params_mi"] == PARAMS_LDA
    assert listada["tareas"] == [
        {"ventana": n, "id_r": tarea["id_r"], "desde": desde, "hasta": hasta, "status_r": "INTERRUPTED",
         "topic_qtty_r": None, "cluster": True}
        for n, (tarea, (desde, hasta)) in enumerate(zip(creada["tareas"], VENTANAS), start=1)]


def test_la_serie_mas_nueva_va_primera_y_los_runs_sueltos_no_aparecen(client, serie, run_terminado):
    _crear(client, serie, solo_primera=True)
    series = client.get("/evolucion/series").json()
    assert series[0]["nombre"] == serie["nombre"]
    assert run_terminado["id_r"] not in {t["id_r"] for s in series for t in s["tareas"]}


# ── Analizar ─────────────────────────────────────────────────────────────────

CLAVES_DEL_REPORTE = {
    "config", "comparacion_modos", "geometria", "advertencias", "resumen", "medidas_por_par", "acuerdos",
    "comparacion", "ventanas", "corrientes", "corrientes_persistentes", "vinculos", "eventos", "totales"}


@pytest.mark.lento
def test_analizar_dos_runs_devuelve_el_reporte(client, run_terminado, otro_run):
    ids = [run_terminado["id_r"], otro_run]
    respuesta = client.post("/evolucion/analizar", json={"runs": ids})
    assert respuesta.status_code == 200, respuesta.text
    reporte = respuesta.json()
    assert set(reporte) == CLAVES_DEL_REPORTE
    # Sin más parámetros: por palabras, umbral 0,30 y corrientes conectadas.
    assert reporte["config"] == {"metodo": "palabras", "umbral": 0.3, "modo_corrientes": "conectadas"}
    assert reporte["medidas_por_par"] == [["palabras"]]
    assert [v["id_r"] for v in reporte["ventanas"]] == ids
    assert reporte["resumen"]["ventanas"] == 2
    assert set(reporte["comparacion_modos"]) == {"conectadas", "mutuas"}

    for ventana, id_r in zip(reporte["ventanas"], ids):
        assert (ventana["desde"], ventana["hasta"]) == (run_terminado["fecha"], run_terminado["fecha"])
        assert set(ventana["topicos"][0]) == {"posicion", "id_dt", "etiqueta", "mensajes", "es_outlier", "sin_contenido"}
        # Los mensajes de la ventana son los que el run tiene asignados.
        por_dia = client.get(f"/runs/{id_r}/topicos/por-dia").json()["filas"]
        assert ventana["total"] == sum(f["messages"] for f in por_dia)
        assert {t["id_dt"]: t["mensajes"] for t in ventana["topicos"] if t["mensajes"]} == {
            f["id_dt"]: f["messages"] for f in por_dia}

    # Los dos runs son del mismo día: no forman una serie, y se avisa.
    assert reporte["geometria"] is None and reporte["comparacion"] is None
    assert "Hay ventanas que empiezan el mismo día: no forman una serie." in reporte["advertencias"]
    # Comparten todos los mensajes: se mide cuánto coinciden las palabras con ellos.
    assert [(a["desde"], a["hasta"], a["medida"]) for a in reporte["acuerdos"]] == [(0, 1, "palabras")]
    assert reporte["acuerdos"][0]["mensajes_compartidos"] == reporte["ventanas"][0]["total"]

    assert reporte["corrientes_persistentes"] == len(reporte["corrientes"])
    assert all(v["score"] >= 0.3 and v["desde"][0] == 0 and v["hasta"][0] == 1 for v in reporte["vinculos"])
    assert "continua" not in {e["tipo"] for e in reporte["eventos"]}
    # Los totales por red de cada ventana suman sus mensajes.
    for w, ventana in enumerate(reporte["ventanas"]):
        assert sum(serie[w] for serie in reporte["totales"]["redes"].values()) == ventana["total"]
        assert sum(serie[w] for serie in reporte["totales"]["foros"].values()) == ventana["total"]


# ── Lo leído de cada run queda en memoria ───────────────────────────────────

@pytest.fixture
def lecturas(monkeypatch):
    """Cuántas veces se leyeron de la base las asignaciones de un run. Arranca con
    la caché vacía."""
    from lib.db_manager import crud
    from lib.topic_evolution import cache

    cache.vaciar()
    leidas = []
    original = crud.topic_assignments
    monkeypatch.setattr(crud, "topic_assignments", lambda s, id_r: (leidas.append(id_r), original(s, id_r))[1])
    yield leidas
    cache.vaciar()


def _analizar(client, ids, **parametros):
    respuesta = client.post("/evolucion/analizar", json={"runs": ids, **parametros})
    assert respuesta.status_code == 200, respuesta.text
    return respuesta.json()


def test_analizar_de_nuevo_no_vuelve_a_leer_los_runs_y_da_lo_mismo(client, run_terminado, otro_run, lecturas):
    ids = [run_terminado["id_r"], otro_run]
    primero = _analizar(client, ids)
    assert sorted(lecturas) == sorted(ids)
    otro_umbral = _analizar(client, ids, umbral=0.5)
    segundo = _analizar(client, ids)
    assert sorted(lecturas) == sorted(ids)          # ni el de otro umbral ni este leyeron la base
    assert segundo == primero
    from lib.topic_evolution import cache
    cache.vaciar()
    assert _analizar(client, ids, umbral=0.5) == otro_umbral


def test_lo_marcado_en_un_analisis_no_pasa_al_siguiente(client, run_terminado, otro_run, lecturas):
    """Con el filtro de ruido, el análisis marca tópicos en el lugar: el siguiente,
    sin el filtro, tiene que salir como si fuera el primero."""
    from lib.topic_evolution import cache

    ids = [run_terminado["id_r"], otro_run]
    sin_filtro_desde_cero = _analizar(client, ids, filtrar_ruido=False)
    cache.vaciar()
    _analizar(client, ids, filtrar_ruido=True)
    assert _analizar(client, ids, filtrar_ruido=False) == sin_filtro_desde_cero


def test_si_un_run_pierde_asignaciones_se_vuelve_a_leer(client, run_terminado, otro_run, lecturas, monkeypatch):
    """La recolección puede borrar mensajes de un run terminado, y con ellos sus
    asignaciones: lo guardado deja de servir."""
    from lib.db_manager import crud

    ids = [run_terminado["id_r"], otro_run]
    _analizar(client, ids)
    contar = crud.contar_asignaciones
    monkeypatch.setattr(crud, "contar_asignaciones",
                        lambda s, id_r: contar(s, id_r) - (id_r == otro_run))
    _analizar(client, ids)
    assert sorted(lecturas) == sorted(ids + [otro_run])


def test_un_run_que_no_termino_no_se_guarda():
    from types import SimpleNamespace

    from lib.topic_evolution import cache

    for estado in ("READY", "RUNNING", "INTERRUPTED", "ERROR"):
        assert cache.clave_de(None, SimpleNamespace(status_r=estado), True) is None


@pytest.mark.lento
def test_analizar_respeta_los_parametros_pedidos(client, run_terminado, otro_run):
    ids = [run_terminado["id_r"], otro_run]
    reporte = client.post("/evolucion/analizar", json={
        "runs": ids, "metodo": "combinado", "umbral": 0.5, "salto": 0, "filtrar_ruido": False,
        "modo_corrientes": "mutuas"}).json()
    assert reporte["config"] == {"metodo": "combinado", "umbral": 0.5, "modo_corrientes": "mutuas"}
    # Con mensajes en común, el combinado suma la medida por mensajes.
    assert reporte["medidas_por_par"] == [["palabras", "mensajes"]]
    assert all(v["score"] >= 0.5 for v in reporte["vinculos"])
    # Con los mejores pares mutuos, cada tópico tiene a lo sumo un vínculo en cada sentido.
    assert len({tuple(v["desde"]) for v in reporte["vinculos"]}) == len(reporte["vinculos"])
    assert len({tuple(v["hasta"]) for v in reporte["vinculos"]}) == len(reporte["vinculos"])
    assert not [e for e in reporte["eventos"] if e["tipo"] in ("se_divide", "se_fusiona")]


@pytest.mark.lento
def test_el_orden_de_los_runs_se_respeta_si_empiezan_el_mismo_dia(client, run_terminado, otro_run):
    ids = [otro_run, run_terminado["id_r"]]
    reporte = client.post("/evolucion/analizar", json={"runs": ids}).json()
    assert [v["id_r"] for v in reporte["ventanas"]] == ids


@pytest.mark.lento
@pytest.mark.parametrize("cuerpo", [
    {"runs": []},
    {"metodo": "telepatia"},
    {"umbral": 0},
    {"umbral": 1.5},
    {"salto": 4},
    {"modo_corrientes": "todas"},
])
def test_un_analisis_mal_pedido_da_422(client, run_terminado, otro_run, cuerpo):
    pedido = {"runs": [run_terminado["id_r"], otro_run], **cuerpo}
    assert client.post("/evolucion/analizar", json=pedido).status_code == 422


@pytest.mark.lento
def test_un_solo_run_o_uno_repetido_da_422(client, run_terminado):
    id_r = run_terminado["id_r"]
    assert client.post("/evolucion/analizar", json={"runs": [id_r]}).status_code == 422
    repetido = client.post("/evolucion/analizar", json={"runs": [id_r, id_r]})
    assert repetido.status_code == 422
    assert "Hay runs repetidos en la serie." in repetido.json()["detail"][0]["msg"]


@pytest.mark.lento
def test_analizar_un_run_que_no_existe_da_404(client, run_terminado):
    respuesta = client.post("/evolucion/analizar", json={"runs": [run_terminado["id_r"], 999999]})
    assert respuesta.status_code == 404 and respuesta.json()["detail"] == "El run 999999 no existe."


@pytest.mark.lento
def test_analizar_un_run_sin_topicos_da_404(client, run_terminado, pipeline_limpieza):
    id_r = client.post("/runs", json={"id_pp": pipeline_limpieza, "desc_r": "Sin tópicos"}).json()["id_r"]
    try:
        respuesta = client.post("/evolucion/analizar", json={"runs": [run_terminado["id_r"], id_r]})
        assert respuesta.status_code == 404
        assert respuesta.json()["detail"] == (
            f"El run {id_r} no tiene tópicos guardados: no terminó o no es de un modelo.")
    finally:
        client.post(f"/runs/{id_r}/interrupt")
        client.delete(f"/runs/{id_r}")
