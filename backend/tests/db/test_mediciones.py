"""Cuántas consultas y cuánto tiempo le cuesta hoy a la base cada pedido que se
quiere hacer más eficiente. **Mide y anota; no afirma nada**: no hay un número
correcto, hay un antes contra el cual comparar el después.

El resultado queda en `tests/cobertura/mediciones.json`. La medición tomada antes de
empezar a optimizar está guardada en `tests/referencias/linea_de_base_eficiencia.json`:
después de cada cambio se vuelve a correr esto y se comparan los dos archivos.

    docker compose -f docker-compose.test.yml run --rm tests pytest -m medicion -s

Qué mirar: `consultas` es lo que dice si se sacó un N+1 (no depende de la máquina);
los milisegundos sirven sólo para comparar dos corridas en la misma máquina. Sobre
la base de prueba los tiempos son chicos: lo que tarda segundos con el corpus real
(el preprocesamiento por lotes, la cobertura) hay que medirlo además allá.
"""

import json
import re
import statistics
import time
from pathlib import Path

import pytest
from sqlalchemy import event

from conftest import nombre_unico, params_de_dia
from lib.db_manager import crud
from lib.db_manager.database import SessionLocal

pytestmark = [pytest.mark.db, pytest.mark.lento, pytest.mark.medicion]

SALIDA = Path(__file__).resolve().parents[1] / "cobertura" / "mediciones.json"
REPETICIONES = 5


class Consultas:
    """Las consultas que salen hacia la base mientras está abierto, con lo que tardó cada una."""

    def __init__(self, engine):
        self.engine = engine
        self.hechas: list[tuple[str, float]] = []

    def _antes(self, conn, cursor, statement, parameters, context, executemany):
        context._inicio_medicion = time.perf_counter()

    def _despues(self, conn, cursor, statement, parameters, context, executemany):
        self.hechas.append((statement, (time.perf_counter() - context._inicio_medicion) * 1000))

    def __enter__(self):
        event.listen(self.engine, "before_cursor_execute", self._antes)
        event.listen(self.engine, "after_cursor_execute", self._despues)
        return self

    def __exit__(self, *exc):
        event.remove(self.engine, "before_cursor_execute", self._antes)
        event.remove(self.engine, "after_cursor_execute", self._despues)


def _tabla_principal(sql: str) -> str:
    """De dónde lee o dónde escribe una consulta, para agruparlas: `SELECT run`."""
    limpio = " ".join(sql.split())
    verbo = limpio.split(" ", 1)[0].upper()
    tabla = re.search(r"\b(?:FROM|INTO|UPDATE)\s+`?(\w+)`?", limpio, re.IGNORECASE)
    return f"{verbo} {tabla.group(1) if tabla else '?'}"


def _medir(engine, accion, repeticiones=REPETICIONES) -> dict:
    """Corre `accion` varias veces y resume: consultas por corrida y tiempos."""
    cantidades, por_tabla, totales, en_base = [], {}, [], []
    for _ in range(repeticiones):
        with Consultas(engine) as consultas:
            inicio = time.perf_counter()
            accion()
            totales.append((time.perf_counter() - inicio) * 1000)
        cantidades.append(len(consultas.hechas))
        en_base.append(sum(ms for _, ms in consultas.hechas))
        por_tabla = {}
        for sql, _ in consultas.hechas:
            clave = _tabla_principal(sql)
            por_tabla[clave] = por_tabla.get(clave, 0) + 1
    return {
        "consultas": cantidades[-1],
        "consultas_iguales_en_cada_corrida": len(set(cantidades)) == 1,
        "consultas_por_tabla": dict(sorted(por_tabla.items())),
        "ms_total_mediana": round(statistics.median(totales), 1),
        "ms_total_minimo": round(min(totales), 1),
        "ms_en_la_base_mediana": round(statistics.median(en_base), 1),
    }


@pytest.fixture(scope="module")
def mediciones():
    """Lo que anota cada test. Al terminar el archivo, se escribe todo junto."""
    anotadas: dict = {}
    yield anotadas
    SALIDA.parent.mkdir(parents=True, exist_ok=True)
    SALIDA.write_text(json.dumps(anotadas, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"\nMediciones en {SALIDA}:")
    for nombre, m in sorted(anotadas.items()):
        if "consultas" in m:
            print(f"  {nombre:<46} {m['consultas']:>4} consultas  {m['ms_total_mediana']:>8.1f} ms")


def _get(client, ruta, **params):
    def pedir():
        respuesta = client.get(ruta, params=params)
        assert respuesta.status_code == 200, (ruta, respuesta.text)
    return pedir


def _contexto(client) -> dict:
    """De qué tamaño es lo que hay en la base: sin esto, dos mediciones no se comparan."""
    runs = client.get("/runs").json()
    return {
        "runs": len(runs),
        "runs_con_modelo": sum(r["id_mi"] is not None for r in runs),
        "instancias_distintas_en_runs": len({r["id_mi"] for r in runs if r["id_mi"] is not None}),
        "instancias": len(client.get("/model-instances").json()),
        "evaluaciones": len(client.get("/evaluations").json()),
        "series": len(client.get("/evolucion/series").json()),
    }


def test_medir_los_listados_que_se_refrescan_solos(client, engine, mediciones, run_terminado, otro_run):
    """Los que el frontend pide cada pocos segundos (Tareas, Dashboard, Evolución)."""
    mediciones["_contexto"] = _contexto(client)
    mediciones["GET /runs"] = _medir(engine, _get(client, "/runs"))
    mediciones["GET /runs/{id}"] = _medir(engine, _get(client, f"/runs/{run_terminado['id_r']}"))
    mediciones["GET /model-instances"] = _medir(engine, _get(client, "/model-instances"))
    mediciones["GET /evolucion/series"] = _medir(engine, _get(client, "/evolucion/series"))
    mediciones["GET /evaluations"] = _medir(engine, _get(client, "/evaluations"))
    mediciones["GET /runs/{id}/evaluations"] = _medir(engine, _get(client, f"/runs/{run_terminado['id_r']}/evaluations"))


def test_medir_el_progreso_y_el_log_de_un_run(client, engine, mediciones, run_terminado):
    """No consultan la base: leen el log entero en cada pedido. Importa el tiempo."""
    id_r = run_terminado["id_r"]
    lineas = len(client.get(f"/runs/{id_r}/log").json()["lineas"])
    mediciones["GET /runs/{id}/progress"] = {**_medir(engine, _get(client, f"/runs/{id_r}/progress")),
                                             "lineas_del_log": lineas}
    mediciones["GET /runs/{id}/log"] = {**_medir(engine, _get(client, f"/runs/{id_r}/log")), "lineas_del_log": lineas}


def test_medir_la_cobertura_y_lo_que_la_usa(client, engine, mediciones, run_terminado):
    id_r = run_terminado["id_r"]
    mediciones["GET /runs/{id}/cobertura"] = _medir(engine, _get(client, f"/runs/{id_r}/cobertura"))
    mediciones["GET /runs/{id}/exportar/yaml"] = _medir(engine, _get(client, f"/runs/{id_r}/exportar/yaml"))
    mediciones["GET /resumen"] = _medir(engine, _get(client, "/resumen"))


def test_medir_los_topicos_de_un_run(client, engine, mediciones, run_terminado, otro_run):
    id_r = run_terminado["id_r"]
    id_dt = client.get(f"/runs/{id_r}/topicos/relaciones").json()["topicos"][0]["id_dt"]
    for orden in ("azar", "probabilidad"):
        mediciones[f"GET /runs/{{id}}/topicos/{{id_dt}}/mensajes ({orden})"] = _medir(
            engine, _get(client, f"/runs/{id_r}/topicos/{id_dt}/mensajes", orden=orden, n=20))
    mediciones["GET /runs/{id}/topicos/relaciones"] = _medir(engine, _get(client, f"/runs/{id_r}/topicos/relaciones"))

    def analizar():
        assert client.post("/evolucion/analizar", json={"runs": [id_r, otro_run]}).status_code == 200
    mediciones["POST /evolucion/analizar (2 runs)"] = _medir(engine, analizar)


def test_medir_el_preprocesamiento_por_lotes(client, engine, mediciones, orquestador, snapshot_2019, dia_chico,
                                             monkeypatch):
    """Con un lote chico, para que haya varios: cuántas consultas hace y cuánto tarda
    en buscar cada lote. Lo que se quiere ver es si buscar el lote 10 cuesta más que
    buscar el 1 (hoy cada búsqueda arranca desde el principio)."""
    from lib.joblog import JobLog, nombre_corrida_run

    modulos = {m["name_p"]: m["id_p"] for m in client.get("/preprocessing/modules").json()}
    id_pp = client.post("/preprocessing/pipelines", json={"name_pp": nombre_unico("medicion")}).json()["id_pp"]
    client.put(f"/preprocessing/pipelines/{id_pp}/sequence", json={"secuencia": [modulos["Identidad"]]})
    id_r = client.post("/runs", json={
        "id_pp": id_pp, "id_ss": snapshot_2019.id_ss, "for_cluster": True, "desc_r": "Medición del preprocesamiento",
        "params_r": params_de_dia(dia_chico)}).json()["id_r"]
    lote = 10
    monkeypatch.setattr(orquestador, "TAMAÑO_LOTE", lote)

    with SessionLocal() as sesion, Consultas(engine) as consultas:
        run = crud.obtener_run(sesion, id_r)
        inicio = time.perf_counter()
        orquestador._ejecutar_preprocesamiento(run, JobLog("processing", nombre_corrida_run(id_r)), sesion)
        total = (time.perf_counter() - inicio) * 1000

    busquedas = [round(ms, 2) for sql, ms in consultas.hechas
                 if sql.lstrip().upper().startswith("SELECT") and " LIMIT " in sql.upper()]
    por_tabla: dict = {}
    for sql, _ in consultas.hechas:
        por_tabla[_tabla_principal(sql)] = por_tabla.get(_tabla_principal(sql), 0) + 1
    mediciones["preprocesamiento por lotes"] = {
        "mensajes": dia_chico["cantidad"], "tamano_de_lote": lote,
        "lotes": -(-dia_chico["cantidad"] // lote),
        "consultas": len(consultas.hechas),
        "consultas_por_tabla": dict(sorted(por_tabla.items())),
        "ms_total_mediana": round(total, 1),
        "ms_de_cada_busqueda_de_lote": busquedas,
    }
    assert client.get(f"/runs/{id_r}/cobertura").json()["completo"] is True
    assert client.delete(f"/runs/{id_r}").status_code == 200
