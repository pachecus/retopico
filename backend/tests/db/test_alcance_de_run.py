"""El alcance de un run: qué mensajes le tocan según su snapshot y su `params_r`
(fechas, idioma, confianza y foros).

Ese alcance se arma en varios lugares, y todos tienen que dar los mismos mensajes:

- `crud.mensajes_para_run`: lo que el orquestador local preprocesa;
- `crud.mensajes_limpios_para_run`: lo que ve el modelo;
- `GET /runs/{id}/exportar/csv`: lo que se lleva al cluster;
- `GET /runs/{id}/cobertura` y `/mensajes/conteo`: los números que se muestran;
- `crud.contar_ids_en_alcance`: lo que se acepta al importar del cluster.

Si dos divergen, el cluster y el orquestador local procesan universos distintos sin
que nada avise. Acá se compara cada uno, para cada combinación de filtros, contra
una consulta escrita a mano (`_esperados`), que no usa nada de `crud`.

Todo sobre el 1 de marzo de 2019, preprocesado entero con un pipeline propio.
"""

import csv
import io

import pytest
from sqlalchemy import bindparam, text
from sqlalchemy.dialects import mysql

from conftest import ID_SNAPSHOT_2019, nombre_unico
from contratos import comparar_valor
from lib.db_manager import crud
from lib.db_manager.database import SessionLocal
from lib.db_manager.models import Run

pytestmark = [pytest.mark.db, pytest.mark.lento]

DIA = "2019-03-01"
SIN_DETECTAR = crud.IDIOMA_SIN_DETECTAR
# Cuántos mensajes del día quedan con el texto limpio vacío: el modelo no los ve.
VACIOS = 5


# ── La consulta de referencia ────────────────────────────────────────────────

def _esperados(session, params: dict, max_id: int | None) -> list[int]:
    """Los `id_m` del alcance, con una consulta escrita a mano.

    Las fechas son días enteros (de las 00:00:00 a las 23:59:59.999999); el idioma
    «sin detectar» es `language_m IS NULL`; un rango de confianza deja afuera a los
    que no tienen ninguna; y `foros` es una lista de incluidos.
    """
    condiciones, valores, listas = ["1 = 1"], {}, []
    if max_id is not None:
        condiciones.append("m.id_m <= :max_id")
        valores["max_id"] = max_id
    if params.get("fecha_inicio"):
        condiciones.append("m.date_m >= :desde")
        valores["desde"] = f"{params['fecha_inicio']} 00:00:00"
    if params.get("fecha_fin"):
        condiciones.append("m.date_m <= :hasta")
        valores["hasta"] = f"{params['fecha_fin']} 23:59:59.999999"
    idiomas = params.get("idiomas") or []
    codigos = [i for i in idiomas if i != SIN_DETECTAR]
    if idiomas:
        partes = []
        if codigos:
            partes.append("m.language_m IN :idiomas")
            valores["idiomas"] = codigos
            listas.append("idiomas")
        if SIN_DETECTAR in idiomas:
            partes.append("m.language_m IS NULL")
        condiciones.append("(" + " OR ".join(partes) + ")")
    if params.get("prob_min") is not None:
        condiciones.append("m.language_probability_m >= :prob_min")
        valores["prob_min"] = params["prob_min"]
    if params.get("prob_max") is not None:
        condiciones.append("m.language_probability_m <= :prob_max")
        valores["prob_max"] = params["prob_max"]
    if "foros" in params:
        if not params["foros"]:
            return []
        condiciones.append("t.id_f IN :foros")
        valores["foros"] = params["foros"]
        listas.append("foros")
    consulta = text("SELECT m.id_m FROM messages m JOIN thread t ON t.id_t = m.id_t WHERE "
                    + " AND ".join(condiciones) + " ORDER BY m.id_m")
    consulta = consulta.bindparams(*(bindparam(nombre, expanding=True) for nombre in listas))
    return [fila[0] for fila in session.execute(consulta, valores)]


# ── El día preprocesado ──────────────────────────────────────────────────────

@pytest.fixture(scope="module")
def foros_del_dia(engine):
    """Los dos foros con más mensajes ese día."""
    with SessionLocal() as sesion:
        filas = sesion.execute(text(
            "SELECT t.id_f, COUNT(*) AS n FROM messages m JOIN thread t ON t.id_t = m.id_t "
            "WHERE m.date_m >= :desde AND m.date_m <= :hasta GROUP BY t.id_f ORDER BY n DESC, t.id_f LIMIT 2"),
            {"desde": f"{DIA} 00:00:00", "hasta": f"{DIA} 23:59:59.999999"}).all()
    return [fila[0] for fila in filas]


@pytest.fixture(scope="module")
def procesado(client, snapshot_2019):
    """Un pipeline propio con todo el día preprocesado, importando el CSV de una tarea
    del cluster. A los primeros `VACIOS` mensajes les queda el texto limpio vacío."""
    modulos = {m["name_p"]: m["id_p"] for m in client.get("/preprocessing/modules").json()}
    id_pp = client.post("/preprocessing/pipelines", json={"name_pp": nombre_unico("alcance")}).json()["id_pp"]
    client.put(f"/preprocessing/pipelines/{id_pp}/sequence", json={"secuencia": [modulos["Identidad"]]})
    id_r = client.post("/runs", json={
        "id_pp": id_pp, "id_ss": snapshot_2019.id_ss, "for_cluster": True, "desc_r": "Alcance: el día entero",
        "params_r": {"fecha_inicio": DIA, "fecha_fin": DIA}}).json()["id_r"]
    ids = sorted(int(f["id_m"]) for f in csv.DictReader(io.StringIO(client.get(f"/runs/{id_r}/exportar/csv").text)))
    vacios = set(ids[:VACIOS])
    contenido = "id_m,mensaje_procesado\n" + "".join(
        f"{i},\n" if i in vacios else f"{i},texto {i}\n" for i in ids)
    respuesta = client.post(f"/runs/{id_r}/importar", files={"archivo": (f"run_{id_r}_procesado.csv", contenido.encode())})
    assert respuesta.status_code == 200 and respuesta.json()["importados"] == len(ids), respuesta.text
    return {"id_pp": id_pp, "ids": set(ids), "vacios": vacios}


def _combinaciones(foros):
    """`{nombre: (params_r, con_snapshot)}`: cada filtro solo y varios juntos."""
    dia = {"fecha_inicio": DIA, "fecha_fin": DIA}
    return {
        "el día": (dia, True),
        "el día, sin snapshot": (dia, False),
        "español": ({**dia, "idiomas": ["es"]}, True),
        "español o portugués": ({**dia, "idiomas": ["es", "pt"]}, True),
        "sin detectar": ({**dia, "idiomas": [SIN_DETECTAR]}, True),
        "español o sin detectar": ({**dia, "idiomas": ["es", SIN_DETECTAR]}, True),
        "sin filtro de idioma (lista vacía)": ({**dia, "idiomas": []}, True),
        "confianza desde 0,9": ({**dia, "prob_min": 0.9}, True),
        "confianza hasta 0,5": ({**dia, "prob_max": 0.5}, True),
        "confianza entre 0,5 y 0,9": ({**dia, "prob_min": 0.5, "prob_max": 0.9}, True),
        "confianza desde 0": ({**dia, "prob_min": 0.0}, True),
        "un foro": ({**dia, "foros": foros[:1]}, True),
        "dos foros": ({**dia, "foros": foros}, True),
        "todo junto": ({**dia, "idiomas": ["es"], "prob_min": 0.8, "foros": foros}, True),
        "dos días": ({"fecha_inicio": DIA, "fecha_fin": "2019-03-02"}, True),
        "desde el último día del año": ({"fecha_inicio": "2019-12-31"}, True),
        "hasta el primer día del año": ({"fecha_fin": "2019-01-01"}, True),
    }


NOMBRES = list(_combinaciones([0, 0]))


@pytest.fixture(scope="module")
def tareas(client, snapshot_2019, procesado, foros_del_dia):
    """Una tarea del cluster por combinación, con el pipeline del día preprocesado.
    Nacen fuera de la cola y sin resultados: se borran al terminar."""
    creadas = {}
    for nombre, (params, con_snapshot) in _combinaciones(foros_del_dia).items():
        respuesta = client.post("/runs", json={
            "id_pp": procesado["id_pp"], "id_ss": snapshot_2019.id_ss if con_snapshot else None,
            "for_cluster": True, "desc_r": f"Alcance: {nombre}", "params_r": params})
        assert respuesta.status_code == 201, (nombre, respuesta.text)
        creadas[nombre] = {"id_r": respuesta.json()["id_r"], "params": params,
                           "max_id": snapshot_2019.max_id_m_ss if con_snapshot else None}
    yield creadas
    for tarea in creadas.values():
        assert client.delete(f"/runs/{tarea['id_r']}").status_code == 200


@pytest.fixture(scope="module")
def esperados(tareas, engine):
    """Los mensajes de cada combinación según la consulta de referencia."""
    with SessionLocal() as sesion:
        return {nombre: _esperados(sesion, tarea["params"], tarea["max_id"]) for nombre, tarea in tareas.items()}


def _sin_procesar(tarea, snapshot):
    """El mismo alcance, con un pipeline que no procesó nada: sin guardar en la base."""
    run = Run(id_pp=999_999_999, id_ss=snapshot.id_ss if tarea["max_id"] else None, params_r=tarea["params"])
    if tarea["max_id"]:
        run.snapshot_1 = snapshot
    return run


# ── Cada lugar da los mismos mensajes ────────────────────────────────────────

def test_las_combinaciones_cubren_casos_con_y_sin_mensajes(esperados, procesado):
    assert set(esperados["el día"]) == procesado["ids"]
    # Los filtros recortan de verdad: si no, compararlos no probaría nada.
    assert 0 < len(esperados["español"]) < len(esperados["el día"])
    assert 0 < len(esperados["un foro"]) < len(esperados["dos foros"]) < len(esperados["el día"])
    assert 0 < len(esperados["todo junto"]) < len(esperados["español"])
    assert len(esperados["dos días"]) > len(esperados["el día"])
    assert esperados["sin detectar"] == []          # el snapshot tiene el idioma en todos
    assert esperados["español o sin detectar"] == esperados["español"]
    assert esperados["sin filtro de idioma (lista vacía)"] == esperados["el día"]
    assert esperados["desde el último día del año"] and esperados["hasta el primer día del año"]


@pytest.mark.parametrize("nombre", NOMBRES)
def test_el_orquestador_local_preprocesa_los_mensajes_del_alcance(tareas, esperados, snapshot_2019, nombre):
    with SessionLocal() as sesion:
        ids = [m.id_m for m in crud.mensajes_para_run(sesion, _sin_procesar(tareas[nombre], snapshot_2019))]
    assert ids == esperados[nombre]                 # los mismos y en orden de id


@pytest.mark.parametrize("nombre", NOMBRES)
def test_el_csv_que_va_al_cluster_trae_los_mensajes_del_alcance(client, tareas, esperados, nombre):
    respuesta = client.get(f"/runs/{tareas[nombre]['id_r']}/exportar/csv")
    assert respuesta.status_code == 200
    assert [int(f["id_m"]) for f in csv.DictReader(io.StringIO(respuesta.text))] == esperados[nombre]


@pytest.mark.parametrize("nombre", NOMBRES)
def test_el_conteo_y_la_cobertura_cuentan_los_mensajes_del_alcance(client, tareas, esperados, procesado, nombre):
    tarea = tareas[nombre]
    cobertura = client.get(f"/runs/{tarea['id_r']}/cobertura").json()
    ya = len(set(esperados[nombre]) & procesado["ids"])
    assert cobertura == {"id_r": tarea["id_r"], "total": len(esperados[nombre]), "ya_procesados": ya,
                         "faltan": len(esperados[nombre]) - ya,
                         "completo": bool(esperados[nombre]) and ya == len(esperados[nombre])}
    # /mensajes/conteo, con los mismos filtros, es el número que se ve al encolar.
    params = dict(tarea["params"])
    conteo = client.get("/mensajes/conteo", params={
        **params, **({"id_ss": ID_SNAPSHOT_2019} if tarea["max_id"] else {})}).json()["cantidad"]
    assert conteo == len(esperados[nombre])


@pytest.mark.parametrize("nombre", NOMBRES)
def test_lo_pendiente_y_lo_que_ve_el_modelo_parten_el_alcance(tareas, esperados, procesado, nombre):
    with SessionLocal() as sesion:
        run = crud.obtener_run(sesion, tareas[nombre]["id_r"])
        pendientes = [m.id_m for m in crud.mensajes_para_run(sesion, run)]
        limpios = crud.mensajes_limpios_para_run(sesion, run).all()
    en_alcance = esperados[nombre]
    # Lo que falta preprocesar: lo del alcance que el pipeline todavía no procesó.
    assert pendientes == [i for i in en_alcance if i not in procesado["ids"]]
    # Lo que ve el modelo: lo ya procesado, menos lo que quedó con el texto vacío.
    assert [f.id_m for f in limpios] == [
        i for i in en_alcance if i in procesado["ids"] and i not in procesado["vacios"]]
    assert all(f.clean_message_mv == f"texto {f.id_m}" for f in limpios)


@pytest.mark.parametrize("nombre", NOMBRES)
def test_al_importar_del_cluster_se_aceptan_solo_los_mensajes_del_alcance(tareas, esperados, procesado, nombre):
    tarea = tareas[nombre]
    en_alcance = set(esperados[nombre])
    # Un lote con mensajes de adentro y de afuera del alcance, y uno que no existe.
    lote = sorted(procesado["ids"])[:300] + sorted(en_alcance)[:300] + [999_999_999_999]
    lote = list(dict.fromkeys(lote))
    with SessionLocal() as sesion:
        run = crud.obtener_run(sesion, tarea["id_r"])
        params = run.params_r or {}
        from datetime import date
        contados = crud.contar_ids_en_alcance(
            sesion, lote, run.id_ss,
            date.fromisoformat(params["fecha_inicio"]) if params.get("fecha_inicio") else None,
            date.fromisoformat(params["fecha_fin"]) if params.get("fecha_fin") else None,
            **crud.run_language_filters(run), **crud.run_forum_filter(run))
    assert contados == len(en_alcance & set(lote))


def test_los_textos_para_el_cluster_son_los_que_ve_el_modelo(client, tareas, esperados, procesado):
    """Con el preprocesamiento completo se lleva al cluster el CSV de textos limpios."""
    respuesta = client.get(f"/runs/{tareas['español']['id_r']}/exportar/textos")
    assert respuesta.status_code == 200, respuesta.text
    filas = list(csv.DictReader(io.StringIO(respuesta.text)))
    assert [int(f["id_m"]) for f in filas] == [i for i in esperados["español"] if i not in procesado["vacios"]]
    assert all(f["mensaje_procesado"] == f"texto {f['id_m']}" for f in filas)


def test_con_el_preprocesamiento_incompleto_no_se_exportan_los_textos(client, tareas, esperados, procesado):
    respuesta = client.get(f"/runs/{tareas['dos días']['id_r']}/exportar/textos")
    faltan = len(esperados["dos días"]) - len(procesado["ids"])
    assert respuesta.status_code == 409
    assert respuesta.json()["detail"].startswith(
        f"Faltan preprocesar {faltan} de {len(esperados['dos días'])} mensajes")


# ── Sin fechas, sobre el corpus entero ───────────────────────────────────────

@pytest.mark.parametrize("params, con_snapshot", [
    ({}, True),
    ({}, False),
    ({"idiomas": ["pt"]}, True),
    ({"prob_max": 0.3}, True),
    ({"idiomas": ["en"], "prob_min": 0.9}, False),
], ids=["snapshot", "todo", "portugués", "confianza baja", "inglés confiable"])
def test_sin_fechas_el_alcance_cuenta_lo_mismo_por_cada_camino(client, snapshot_2019, params, con_snapshot):
    """Sobre el corpus entero se comparan las cantidades, no los ids."""
    tarea = {"params": params, "max_id": snapshot_2019.max_id_m_ss if con_snapshot else None}
    with SessionLocal() as sesion:
        esperado = len(_esperados(sesion, params, tarea["max_id"]))
        del_orquestador = crud.mensajes_para_run(sesion, _sin_procesar(tarea, snapshot_2019)).count()
    conteo = client.get("/mensajes/conteo", params={
        **params, **({"id_ss": snapshot_2019.id_ss} if con_snapshot else {})}).json()["cantidad"]
    assert del_orquestador == conteo == esperado > 0


# ── Los bordes ───────────────────────────────────────────────────────────────

def test_una_lista_de_foros_vacia_no_deja_pasar_nada(snapshot_2019):
    # No es "todos": un run al que se le sacaron todas las fuentes no corre sobre el corpus.
    tarea = {"params": {"fecha_inicio": DIA, "fecha_fin": DIA, "foros": []}, "max_id": snapshot_2019.max_id_m_ss}
    with SessionLocal() as sesion:
        assert crud.mensajes_para_run(sesion, _sin_procesar(tarea, snapshot_2019)).count() == 0
        assert crud.contar_mensajes_filtrados(sesion, None, None, None, None, None, foros=[]) == 0


def test_un_foro_que_no_existe_no_rompe_y_no_trae_nada(snapshot_2019):
    tarea = {"params": {"fecha_inicio": DIA, "fecha_fin": DIA, "foros": [999_999]}, "max_id": None}
    with SessionLocal() as sesion:
        assert crud.mensajes_para_run(sesion, _sin_procesar(tarea, snapshot_2019)).count() == 0


def test_las_fechas_incluyen_el_dia_entero(snapshot_2019, esperados):
    """Del primer segundo al último del día: ni se pierde el final ni entra el día siguiente."""
    with SessionLocal() as sesion:
        fechas = [f[0] for f in sesion.execute(
            text("SELECT date_m FROM messages WHERE id_m IN :ids").bindparams(bindparam("ids", expanding=True)),
            {"ids": esperados["el día"]})]
    assert {f.date().isoformat() for f in fechas} == {DIA}
    # El día tiene mensajes de la madrugada y de la noche: los bordes se están probando.
    assert min(fechas).hour == 0 and max(fechas).hour == 23


def test_los_filtros_de_un_run_salen_de_params_r():
    run = Run(id_pp=1, params_r={"idiomas": ["es"], "prob_min": 0.5, "foros": [3, 4], "otra": "cosa"})
    assert crud.run_language_filters(run) == {"idiomas": ["es"], "prob_min": 0.5, "prob_max": None}
    assert crud.run_forum_filter(run) == {"foros": [3, 4]}
    vacio = Run(id_pp=1, params_r=None)
    assert crud.run_language_filters(vacio) == {"idiomas": None, "prob_min": None, "prob_max": None}
    assert crud.run_forum_filter(vacio) == {"foros": None}
    # Una lista de idiomas vacía es "sin filtro"; una de foros vacía, no (ver arriba).
    assert crud.run_language_filters(Run(id_pp=1, params_r={"idiomas": []}))["idiomas"] is None
    assert crud.run_forum_filter(Run(id_pp=1, params_r={"foros": []})) == {"foros": []}


# ── El SQL de cada consulta ──────────────────────────────────────────────────

def _sql(consulta) -> str:
    """El SQL que le llega a MariaDB, con los valores puestos."""
    return str(consulta.statement.compile(dialect=mysql.dialect(), compile_kwargs={"literal_binds": True}))


@pytest.mark.referencias
def test_el_sql_del_alcance_no_cambio(snapshot_2019):
    """El texto de cada consulta, para las mismas combinaciones con dos foros fijos.

    Los tests de arriba dicen si dos consultas traen los mismos mensajes; este, si la
    consulta es la misma: un JOIN que se agrega o un filtro que cambia de lugar puede
    traer lo mismo y tardar cincuenta veces más (ver `crud._query_mensajes_filtrados`).
    Si al tocar el alcance el SQL cambia a propósito, se regenera la referencia.
    """
    from datetime import date

    consultas = {}
    with SessionLocal() as sesion:
        for nombre, (params, con_snapshot) in _combinaciones([11, 12]).items():
            tarea = {"params": params, "max_id": snapshot_2019.max_id_m_ss if con_snapshot else None}
            run = _sin_procesar(tarea, snapshot_2019)
            run.id_pp = 77
            desde = date.fromisoformat(params["fecha_inicio"]) if params.get("fecha_inicio") else None
            hasta = date.fromisoformat(params["fecha_fin"]) if params.get("fecha_fin") else None
            filtros = {**crud.run_language_filters(run), **crud.run_forum_filter(run)}
            consultas[nombre] = {
                "mensajes_para_run": _sql(crud.mensajes_para_run(sesion, run)),
                "mensajes_limpios_para_run": _sql(crud.mensajes_limpios_para_run(sesion, run)),
                "exportar_mensajes_filtrados": _sql(crud.exportar_mensajes_filtrados(
                    sesion, desde, hasta, None, run.id_ss, **filtros)),
                "conteo": _sql(crud._query_mensajes_filtrados(sesion, desde, hasta, None, run.id_ss, **filtros)),
            }
    comparar_valor("alcance_sql", consultas)
