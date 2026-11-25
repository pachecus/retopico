"""El orquestador de procesamiento (`orchestrators/processing/main.py`) contra la
base de prueba.

`ciclo()` se corre de verdad: toma lo próximo de la cola, lo pasa a RUNNING, lo
ejecuta y lo cierra según cómo termine. Lo único que se cambia es qué encuentra
en la cola: otros tests dejan runs en READY, así que `proximo_run` devuelve sólo
el run del test y `next_evaluation`, sólo su evaluación.
"""

import pytest

from conftest import _crear, nombre_unico, params_de_dia
from lib.db_manager import crud
from lib.db_manager.database import SessionLocal
from lib.joblog import leer_log, nombre_corrida_run

pytestmark = [pytest.mark.db, pytest.mark.usefixtures("snapshot_2019")]


@pytest.fixture
def run(client, snapshot_2019, dia_chico, pipeline_limpieza):
    """`run(**campos)`: un run nuevo sobre el día chico.

    Al terminar sale de la cola y, si se puede, se borra. Lo que quede en READY
    lo tomaría el orquestador de verdad, o un test que espera la cola vacía. Uno
    con tópicos o evaluaciones no se borra (son resultados): queda INTERRUPTED,
    fuera de la cola, como `run_terminado`.
    """
    creados = []

    def crear(**campos):
        id_r = _crear(client, "/runs", {
            "id_pp": pipeline_limpieza, "id_mi": None, "id_ss": snapshot_2019.id_ss,
            "is_training_r": False, "desc_r": nombre_unico("run"), "params_r": params_de_dia(dia_chico),
            **campos}, "id_r")
        creados.append(id_r)
        return id_r
    yield crear
    for id_r in reversed(creados):
        client.post(f"/runs/{id_r}/interrupt")          # 409 si ya no estaba en READY
        client.delete(f"/runs/{id_r}")                  # 409 si tiene resultados
    with SessionLocal() as sesion:
        en_cola = [i for i in creados if crud.obtener_run(sesion, i) and crud.obtener_run(sesion, i).status_r == "READY"]
    assert not en_cola, f"quedaron en la cola: {en_cola}"


@pytest.fixture
def cola(monkeypatch):
    """`cola(id_r=..., evaluacion=(id_r, id_em))`: lo único que ve `ciclo()`."""
    def armar(id_r=None, evaluacion=None):
        def proximo_run(session):
            return crud.obtener_run(session, id_r) if id_r is not None else None

        def proxima_evaluacion(session):
            if evaluacion is None:
                return None
            from lib.db_manager.models import Evaluation
            ev = session.get(Evaluation, evaluacion)
            return ev if ev is not None and ev.status_ev == "READY" else None
        monkeypatch.setattr(crud, "proximo_run", proximo_run)
        monkeypatch.setattr(crud, "next_evaluation", proxima_evaluacion)
    return armar


def _estado(id_r):
    with SessionLocal() as sesion:
        return crud.obtener_run(sesion, id_r).status_r


def _eventos(id_r):
    return [linea["event"] for linea in leer_log("processing", nombre_corrida_run(id_r))]


def _linea(id_r, evento):
    return next(linea for linea in leer_log("processing", nombre_corrida_run(id_r)) if linea["event"] == evento)


# ── El ciclo ─────────────────────────────────────────────────────────────────

def test_sin_nada_en_la_cola_no_hace_nada(orquestador, cola, monkeypatch):
    cola()
    monkeypatch.setattr(orquestador, "ejecutar", lambda *a: pytest.fail("no había nada que ejecutar"))
    orquestador.ciclo()


def test_un_run_de_preprocesamiento_termina_en_finished(orquestador, cola, run, snapshot_2019, dia_chico):
    id_r = run()
    cola(id_r=id_r)
    orquestador.ciclo()

    assert _estado(id_r) == "FINISHED"
    assert _eventos(id_r)[0] == "start" and _eventos(id_r)[-1] == "end"
    inicio = _linea(id_r, "start")
    assert (inicio["modelo"], inicio["corpus"]) == ("sin modelo", snapshot_2019.name_ss)
    assert _linea(id_r, "end")["status"] == "FINISHED"
    # El total sale antes del primer lote: es lo que usa la barra de progreso.
    assert _linea(id_r, "preprocessing_start")["pending"] <= dia_chico["cantidad"]
    assert _linea(id_r, "preprocesamiento_completo")["procesados"] == _linea(id_r, "preprocessing_start")["pending"]


def test_los_lotes_son_los_pendientes_en_orden_de_a_tramos(orquestador, client, snapshot_2019, dia_chico,
                                                          monkeypatch):
    """Cada lote son los próximos pendientes en orden de `id_m`, sin saltear ni repetir
    ninguno, también cuando el run se retoma con mensajes ya guardados en el medio."""
    from lib.db_manager.models import Run
    from lib.joblog import JobLog

    modulos = {m["name_p"]: m["id_p"] for m in client.get("/preprocessing/modules").json()}
    id_pp = _crear(client, "/preprocessing/pipelines", {"name_pp": nombre_unico("lotes")}, "id_pp")
    client.put(f"/preprocessing/pipelines/{id_pp}/sequence", json={"secuencia": [modulos["Identidad"]]})
    id_r = _crear(client, "/runs", {
        "id_pp": id_pp, "id_ss": snapshot_2019.id_ss, "for_cluster": True, "desc_r": "Lotes",
        "params_r": params_de_dia(dia_chico)}, "id_r")
    try:
        with SessionLocal() as sesion:
            run = crud.obtener_run(sesion, id_r)
            todos = [m.id_m for m in crud.mensajes_para_run(sesion, run)]
            # Un run que se retoma: uno de cada tres ya tiene su versión.
            ya = todos[1::3]
            crud.guardar_versiones_mensajes(sesion, id_pp, [(i, "previa") for i in ya])
            sesion.commit()
        pendientes = [i for i in todos if i not in set(ya)]
        assert len(pendientes) > 20

        lotes = []
        guardar = crud.guardar_versiones_mensajes
        monkeypatch.setattr(crud, "guardar_versiones_mensajes",
                            lambda s, pp, versiones: (lotes.append([i for i, _ in versiones]), guardar(s, pp, versiones)))
        monkeypatch.setattr(orquestador, "TAMAÑO_LOTE", 7)
        with SessionLocal() as sesion:
            orquestador._ejecutar_preprocesamiento(sesion.get(Run, id_r), JobLog("processing", nombre_corrida_run(id_r)),
                                                   sesion)

        assert lotes == [pendientes[i:i + 7] for i in range(0, len(pendientes), 7)]
        assert client.get(f"/runs/{id_r}/cobertura").json()["completo"] is True
    finally:
        assert client.delete(f"/runs/{id_r}").status_code == 200


def test_una_excepcion_cierra_el_run_en_error_con_el_motivo(orquestador, cola, run, monkeypatch):
    id_r = run()
    cola(id_r=id_r)

    def falla(*a):
        raise RuntimeError("se rompió el pipeline")
    monkeypatch.setattr(orquestador, "ejecutar", falla)
    orquestador.ciclo()

    assert _estado(id_r) == "ERROR"
    assert _linea(id_r, "fail")["error"] == "RuntimeError: se rompió el pipeline"
    assert _linea(id_r, "end")["status"] == "ERROR"


def test_las_evaluaciones_se_atienden_antes_que_los_runs(orquestador, monkeypatch):
    llamadas = []
    monkeypatch.setattr(crud, "next_evaluation", lambda session: "una evaluación")
    monkeypatch.setattr(crud, "proximo_run", lambda session: pytest.fail("el run tenía que esperar"))
    monkeypatch.setattr(orquestador, "_evaluation_cycle", lambda ev, session: llamadas.append(ev))
    orquestador.ciclo()
    assert llamadas == ["una evaluación"]


# ── Las evaluaciones que fallan ──────────────────────────────────────────────

@pytest.fixture
def evaluacion(run, client):
    """Una evaluación en READY sobre un run propio (de preprocesamiento: alcanza
    para cargar la entrada, y el resultado del run evaluado de los tests no se toca)."""
    id_r = run()
    id_em = client.get("/evaluation-methods").json()[0]["id_em"]
    with SessionLocal() as sesion:
        crud.enqueue_evaluation(sesion, id_r, id_em)
        sesion.commit()
    return id_r, id_em


def _evaluacion_guardada(id_r, id_em):
    from lib.db_manager.models import Evaluation
    with SessionLocal() as sesion:
        ev = sesion.get(Evaluation, (id_r, id_em))
        return ev.status_ev, ev.results_ev


def test_una_evaluacion_que_falla_queda_en_error_con_el_motivo(orquestador, cola, evaluacion, monkeypatch):
    cola(evaluacion=evaluacion)
    monkeypatch.setattr(orquestador, "requirements", lambda key: frozenset({"topics", "texts"}))

    def falla(key, data):
        raise ValueError("no hay tópicos")
    monkeypatch.setattr(orquestador, "evaluate", falla)
    orquestador.ciclo()

    estado, resultado = _evaluacion_guardada(*evaluacion)
    assert estado == "ERROR" and resultado["error"] == "ValueError: no hay tópicos"


def test_un_metodo_que_pide_embeddings_todavia_no_se_puede_evaluar(orquestador, cola, evaluacion, monkeypatch):
    cola(evaluacion=evaluacion)
    monkeypatch.setattr(orquestador, "requirements", lambda key: frozenset({"embeddings"}))
    orquestador.ciclo()

    estado, resultado = _evaluacion_guardada(*evaluacion)
    assert estado == "ERROR" and resultado["error"].startswith("NotImplementedError: Todavía no hay embeddings")


# ── El modelo ────────────────────────────────────────────────────────────────

def _ejecutar(orquestador, id_r):
    from lib.joblog import JobLog
    with SessionLocal() as sesion:
        corrida = crud.obtener_run(sesion, id_r)
        orquestador.ejecutar(corrida, JobLog("processing", nombre_corrida_run(id_r)), sesion)


def test_un_modelo_sin_textos_limpios_avisa_y_no_entrena(orquestador, client, run, id_modelo_lda, tmp_path,
                                                        monkeypatch):
    from conftest import PARAMS_LDA

    monkeypatch.setattr(orquestador, "MODELOS_DIR", tmp_path)
    # Una instancia propia: `instancia_lda` es de toda la sesión y, si ya corrió
    # `run_terminado`, está entrenada y no admite otro entrenamiento.
    id_mi = _crear(client, "/model-instances", {"id_mdl": id_modelo_lda, "name_mi": nombre_unico("lda"),
                                                "params_mi": PARAMS_LDA}, "id_mi")
    # Un día de antes del corpus: no hay mensajes que preprocesar ni que modelar.
    id_r = run(id_mi=id_mi, is_training_r=True,
               params_r={"fecha_inicio": "2018-06-01", "fecha_fin": "2018-06-01"})
    _ejecutar(orquestador, id_r)
    eventos = _eventos(id_r)
    assert "modelo_sin_corpus" in eventos and "resultados_guardados" not in eventos
    assert not list(tmp_path.glob("modelo_*"))


def test_sin_derivar_hilos_no_calcula_thread_dt(orquestador, client, run, id_modelo_lda, tmp_path, monkeypatch):
    from conftest import PARAMS_LDA
    from lib.db_manager.models import DynamicTopic, ThreadTopic

    monkeypatch.setattr(orquestador, "MODELOS_DIR", tmp_path)
    id_mi = _crear(client, "/model-instances", {"id_mdl": id_modelo_lda, "name_mi": nombre_unico("lda"),
                                                "params_mi": {**PARAMS_LDA, "derivar_hilos": False}}, "id_mi")
    id_r = run(id_mi=id_mi, is_training_r=True)
    _ejecutar(orquestador, id_r)

    assert "hilos_omitidos" in _eventos(id_r) and "resultados_guardados" in _eventos(id_r)
    with SessionLocal() as sesion:
        ids_dt = [i for (i,) in sesion.query(DynamicTopic.id_dt).filter(DynamicTopic.id_r == id_r)]
        assert ids_dt                                                   # los tópicos sí
        assert sesion.query(ThreadTopic).filter(ThreadTopic.id_dt.in_(ids_dt)).count() == 0


def test_inferir_con_un_modelo_que_quedo_en_el_cluster_explica_como_traerlo(
        orquestador, client, run, id_modelo_lda, tmp_path, monkeypatch):
    from conftest import PARAMS_LDA

    monkeypatch.setattr(orquestador, "MODELOS_DIR", tmp_path)          # acá no hay ningún modelo
    id_mi = _crear(client, "/model-instances", {"id_mdl": id_modelo_lda, "name_mi": nombre_unico("lda"),
                                                "params_mi": PARAMS_LDA}, "id_mi")
    entrenamiento = run(id_mi=id_mi, is_training_r=True, for_cluster=True)
    inferencia = run(id_mi=id_mi, is_training_r=False)
    with pytest.raises(FileNotFoundError, match=rf"se entrenó en el cluster \(tarea {entrenamiento}\)"):
        _ejecutar(orquestador, inferencia)


# ── Al arrancar ──────────────────────────────────────────────────────────────

class _Parar(BaseException):
    """Para cortar el `while True` de `main()`: no la atrapa su `except Exception`."""


def test_main_avisa_lo_colgado_y_un_error_del_ciclo_no_lo_tira_abajo(orquestador, monkeypatch, capsys):
    monkeypatch.setattr(orquestador, "check_connection", lambda: None)
    # Sin tocar la base: marcaría INTERRUPTED lo que otros tests dejaron en RUNNING.
    monkeypatch.setattr(crud, "recuperar_runs_colgados", lambda session: 2)
    monkeypatch.setattr(crud, "recover_hung_evaluations", lambda session: 1)
    vueltas = []

    def ciclo():
        vueltas.append(1)
        if len(vueltas) == 1:
            raise RuntimeError("la base no responde")
    monkeypatch.setattr(orquestador, "ciclo", ciclo)

    def dormir(segundos):
        assert segundos == orquestador.INTERVALO_SEGUNDOS
        if len(vueltas) == 2:
            raise _Parar
    monkeypatch.setattr(orquestador.time, "sleep", dormir)

    with pytest.raises(_Parar):
        orquestador.main()
    salida = capsys.readouterr().out
    assert "orquestador de procesamiento arriba (2 corrida(s) y 1 evaluación(es) colgada(s) marcadas INTERRUPTED)" in salida
    assert "error en el ciclo: RuntimeError: la base no responde" in salida
    assert len(vueltas) == 2                                            # siguió después del error
