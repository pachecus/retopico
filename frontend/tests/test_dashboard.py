"""La página Dashboard: qué está pasando, qué requiere atención y cómo van los
modelos. Todo se simula: cada caso depende de cómo estén la cola, los jobs y el
corpus, y la base de prueba no tiene corridas ni recolección en curso.
"""

import pytest

from conftest import textos

pytestmark = pytest.mark.api

PAGINA = "pages/Dashboard.py"


def _run(id_r, estado="FINISHED", **extra):
    return {"id_r": id_r, "status_r": estado, "tipo": "modelo", "desc_r": f"Tarea {id_r}", "params_r": None,
            "id_mi": None, "modelo": None, "instancia": None, "date_r": None, "is_training_r": True, **extra}


def _evaluacion(id_r, metodo, estado="FINISHED", resultado=None):
    return {"id_r": id_r, "name_em": metodo, "status_ev": estado, "global": resultado}


def _job(estado="READY", red="Reddit"):
    return {"id_schedule": 1, "red_social": red, "status_s": estado}


RESUMEN = {"messages": 1000, "messages_without_language": 0}
SNAPSHOTS = [{"id_ss": 1, "name_ss": "viejo", "msg_qtty_ss": 10}, {"id_ss": 2, "name_ss": "2019", "msg_qtty_ss": 1000}]


@pytest.fixture
def pagina(abrir, api):
    """La página con esos datos. Lo no pasado queda en un estado sin nada pendiente."""
    def armar(runs=(), evaluaciones=(), jobs=(), resumen=RESUMEN, foros=(), snapshots=SNAPSHOTS, cobertura=()):
        for ruta, cuerpo in {"/runs": list(runs), "/evaluations": list(evaluaciones),
                             "/scheduler/jobs": list(jobs), "/resumen": resumen,
                             "/collection/foros": list(foros), "/snapshots": list(snapshots),
                             "/preprocessing/coverage": list(cobertura)}.items():
            api.respuestas.setdefault(("GET", ruta), (200, cuerpo))
        return abrir(PAGINA)
    return armar


def _avisos(at):
    return [w.value for w in at.warning]


def _links(at):
    return [p.value for p in at.get("page_link")]


# ── Ahora ────────────────────────────────────────────────────────────────────

def test_cuenta_la_cola_por_estado(pagina):
    at = pagina(runs=[_run(1, "READY"), _run(2, "READY"), _run(3, "ERROR"),
                      _run(4, "INTERRUPTED", params_r={"cluster": True}), _run(5, "INTERRUPTED")],
                evaluaciones=[_evaluacion(1, "npmi", "READY"), _evaluacion(1, "cv", "RUNNING"),
                              _evaluacion(1, "lift", "FINISHED")])
    metricas = {m.label: m.value for m in at.metric}
    # La interrumpida del cluster está esperando su resultado, no cortada.
    assert (metricas["En espera"], metricas["En el cluster"], metricas["Interrumpidas"]) == ("2", "1", "1")
    assert (metricas["Con error"], metricas["Por evaluar"]) == ("1", "2")


def test_lo_que_corre_se_muestra_con_su_progreso(pagina, api):
    api.responder("GET", "/runs/7/progress", {"phase": "Gibbs", "done": 5, "total": 10, "unit": "iteraciones",
                                              "fraction": 0.5})
    at = pagina(runs=[_run(7, "RUNNING", instancia="lda_10")])
    assert ":orange-badge[corriendo] **Tarea 7** · modelo · lda_10" in textos(at)
    assert at.get("progress")[0].proto.value == 50


def test_sin_nada_corriendo_lo_dice(pagina):
    leyendas = [c.value for c in pagina().caption]
    assert "No hay ninguna tarea corriendo." in leyendas
    assert ":material/travel_explore: Recolección sin nada corriendo en este momento." in leyendas


@pytest.mark.parametrize("jobs, texto", [
    ([_job("RUNNING", "Reddit"), _job("RUNNING", "Youtube")],
     ":orange-badge[:material/travel_explore: recolección corriendo] Reddit, Youtube"),
    ([_job("ERROR")], ":red-badge[:material/travel_explore: recolección detenida]"),
])
def test_el_estado_de_la_recoleccion(pagina, jobs, texto):
    assert texto in textos(pagina(jobs=jobs))


def test_si_la_cola_no_carga_se_muestra_el_error(pagina, api):
    api.responder("GET", "/runs", {"detail": "se rompió"}, 500)
    assert "Error 500: se rompió" in [e.value for e in pagina().error]


def test_con_la_base_caida_avisa_que_la_api_esta_degradada(pagina, api):
    api.responder("GET", "/health", {"status": "degraded", "database": "caída", "error": "sin conexión"})
    assert any("API degradada · base: caída. sin conexión" in w.value for w in pagina().warning)


# ── Requiere atención ────────────────────────────────────────────────────────

def test_sin_nada_pendiente_lo_dice(pagina):
    at = pagina()
    assert "Nada pendiente." in [s.value for s in at.success]
    assert _avisos(at) == []


def test_cada_aviso_lleva_a_donde_se_resuelve(pagina):
    at = pagina(runs=[_run(i, "ERROR") for i in range(1, 6)],
                evaluaciones=[_evaluacion(1, "npmi", "ERROR")],
                jobs=[_job("ERROR")],
                foros=[{"id_f": 1, "estado": "sin_identificador"}, {"id_f": 2, "estado": "cubierto"}],
                resumen={"messages": 1500, "messages_without_language": 2500})
    avisos = _avisos(at)
    # Nombra las tres primeras y cuenta el resto.
    assert "5 tarea(s) con error: Tarea 1, Tarea 2, Tarea 3 y 2 más." in avisos
    assert "1 evaluación(es) con error." in avisos
    assert any(a.startswith("Recolección detenida: 1 schedule(s) en ERROR.") for a in avisos)
    assert "1 foro(s) sin identificador: el recolector los saltea." in avisos
    assert any(a.startswith("2.500 mensaje(s) sin idioma detectado") for a in avisos)
    # Contra el snapshot más nuevo (el de id más alto), no contra el más grande.
    assert any(a.startswith("500 mensaje(s) nuevos desde el snapshot «2019»") for a in avisos)
    for link in ("Ir a Tareas", "Ir a Tópicos", "Ir a Recolección", "Ir a Mensajes", "Ir a Snapshots"):
        assert link in _links(at)
    assert "Nada pendiente." not in [s.value for s in at.success]


def test_sin_snapshots_avisa_que_no_es_reproducible(pagina):
    assert "No hay ningún snapshot: las tareas no son reproducibles." in _avisos(pagina(snapshots=[]))


def test_un_snapshot_al_dia_no_avisa(pagina):
    assert not any("nuevos desde el snapshot" in a for a in _avisos(pagina()))


# ── Modelos ──────────────────────────────────────────────────────────────────

def test_el_ultimo_run_y_la_comparacion(pagina):
    runs = [_run(10, id_mi=1, modelo="LDA", instancia="lda", date_r="2026-01-01T10:00:00"),
            _run(12, id_mi=2, modelo="BTM", instancia="btm", is_training_r=False, date_r="2026-01-02T11:30:00"),
            _run(13, "RUNNING", id_mi=3), _run(14)]   # corriendo o sin modelo: no entran
    evaluaciones = [_evaluacion(12, "topic_diversity", resultado={"value": 0.8125, "topics": 20}),
                    _evaluacion(12, "source_flow", resultado={"messages": 1500}),
                    _evaluacion(12, "coherence_npmi", resultado={"value": 0.05}),
                    _evaluacion(10, "coherence_npmi", "ERROR", {"value": 9})]
    at = pagina(runs=runs, evaluaciones=evaluaciones)

    assert ":violet-badge[último run] **#12 · BTM** · inferencia · 2026-01-02 11:30" in textos(at)
    metricas = {m.label: m.value for m in at.metric}
    assert (metricas["Tópicos"], metricas["Diversidad"], metricas["Mensajes asignados"]) == ("20", "0.812", "1.500")
    tabla = next(d.value for d in at.dataframe if "npmi" in d.value)
    assert tabla["id_r"].tolist() == [12, 10]          # del más nuevo al más viejo
    assert tabla["npmi"].tolist()[0] == 0.05
    assert tabla["npmi"].isna().tolist()[1]            # una evaluación con error no cuenta
    assert "Ver tópicos" in _links(at)


def test_un_run_sin_evaluar_muestra_guiones(pagina):
    at = pagina(runs=[_run(10, id_mi=1, modelo="LDA")])
    metricas = {m.label: m.value for m in at.metric}
    assert (metricas["Tópicos"], metricas["Diversidad"], metricas["Mensajes asignados"]) == ("—", "—", "—")


def test_sin_runs_de_modelo_lo_dice(pagina):
    assert "Todavía no terminó ningún run de modelo." in [c.value for c in pagina(runs=[_run(1)]).caption]


def test_la_cobertura_de_cada_pipeline_es_sobre_el_corpus(pagina):
    at = pagina(cobertura=[{"name_pp": "limpieza", "processed": 250}, {"name_pp": "otro", "processed": 1000}])
    tabla = next(d.value for d in at.dataframe if "name_pp" in d.value)
    assert tabla["porcentaje"].tolist() == [25.0, 100.0]


def test_sin_cobertura_lo_dice(pagina):
    assert "Ningún pipeline procesó mensajes todavía." in [c.value for c in pagina().caption]


# ── Accesos rápidos ──────────────────────────────────────────────────────────

def test_hay_un_acceso_por_cada_pagina_del_menu(pagina):
    from components.sidebar import NAV
    links = _links(pagina())
    for _, paginas in NAV:
        for _, etiqueta, _, _ in paginas:
            assert etiqueta in links


# ── Rareza conocida ──────────────────────────────────────────────────────────

def test_rareza_6_un_error_de_la_api_queda_guardado_en_la_cache(pagina, api):
    """Rareza 6 de PLAN_REFACTOR.md: no se corrige en el refactor, se fija cómo es hoy.

    El Dashboard guarda en caché lo que devuelve `fetch`, sea el dato o el error. Si
    la API falla una vez, el dato queda vacío durante lo que dure la caché aunque la
    API ya haya vuelto: acá, sigue avisando que no hay snapshots. La portada lo evita
    a propósito (`_ErrorDeAPI` en `app.py`).
    """
    api.responder("GET", "/snapshots", {"detail": "se cortó la base"}, 500)
    at = pagina()
    sin_snapshots = "No hay ningún snapshot: las tareas no son reproducibles."
    assert any(sin_snapshots in aviso for aviso in _avisos(at))

    # La API vuelve a contestar bien, y la página se reejecuta (un clic, un refresco).
    api.responder("GET", "/snapshots", SNAPSHOTS)
    at.run()
    assert not at.exception
    assert any(sin_snapshots in aviso for aviso in _avisos(at))
