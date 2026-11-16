"""Lo que los endpoints rechazan o cuando hay poco: 404, 400, prompts rotos y logs."""

import json
from types import SimpleNamespace

import pytest

from conftest import PARAMS_LDA, nombre_unico

pytestmark = pytest.mark.db


# ── Instancias ───────────────────────────────────────────────────────────────

@pytest.mark.parametrize("cuerpo", [{"name_mi": "x"}, {"params_mi": PARAMS_LDA}])
def test_editar_una_instancia_inexistente_da_404(client, cuerpo):
    assert client.patch("/model-instances/999999", json=cuerpo).status_code == 404


def test_renombrar_una_instancia_no_toca_sus_parametros(client, id_modelo_lda):
    id_mi = client.post("/model-instances", json={"id_mdl": id_modelo_lda, "name_mi": nombre_unico("renombrar"),
                                                  "params_mi": PARAMS_LDA}).json()["id_mi"]
    nombre = nombre_unico("renombrada")
    assert client.patch(f"/model-instances/{id_mi}", json={"name_mi": nombre}).status_code == 200
    instancia = next(i for i in client.get("/model-instances").json() if i["id_mi"] == id_mi)
    assert instancia["name_mi"] == nombre and instancia["params_mi"] == PARAMS_LDA
    client.delete(f"/model-instances/{id_mi}")


# ── Prompts ──────────────────────────────────────────────────────────────────

@pytest.fixture
def prompt_existente(client):
    prompts = [p for p in client.get("/prompts").json() if not p.get("error")]
    if not prompts:
        pytest.skip("El catálogo de prompts está vacío (lib/prompts_llm/catalogo no se versiona)")
    return client.get(f"/prompts/{prompts[0]['id']}").json()


@pytest.fixture
def prompt_roto(catalogo_de_prompts):
    """YAML válido, pero que no es un prompt."""
    (catalogo_de_prompts / "roto.yaml").write_text("nombre: solo esto\n", encoding="utf-8")
    return "roto"


@pytest.fixture
def yaml_roto(catalogo_de_prompts):
    """Un archivo que ni siquiera se puede parsear: un YAML mal copiado."""
    (catalogo_de_prompts / "roto.yaml").write_text("esto: [no se cierra\n", encoding="utf-8")
    return "roto"


def _params_llm(id_prompt):
    return {"proveedor": "huggingface", "model": "Qwen/Qwen2.5-1.5B-Instruct", "prompt": id_prompt,
            "prompt_format": "auto", "num_topics": 5, "sample_size": 10, "lote_descubrimiento": 5,
            "lote_asignacion": 5, "max_chars_per_message": 100, "max_new_tokens": 100, "temperature": 0.0,
            "seed": 1, "dispositivo": "cpu", "precision": "float32"}


@pytest.fixture
def id_llm(client):
    return next(m["id_mdl"] for m in client.get("/models").json() if m["name_mdl"] == "LLM")


@pytest.mark.parametrize("ruta", ["/prompts/roto", "/prompts/roto/yaml"])
def test_un_prompt_roto_avisa_al_leerlo(client, prompt_roto, ruta):
    assert client.get(ruta).status_code == 409


def test_un_prompt_roto_no_se_puede_usar_en_una_instancia(client, prompt_roto, id_llm):
    respuesta = client.post("/model-instances", json={"id_mdl": id_llm, "name_mi": nombre_unico("llm_roto"),
                                                      "params_mi": _params_llm(prompt_roto)})
    assert respuesta.status_code == 400 and "no es válido" in respuesta.json()["detail"]


_YAML_ROTO = ("prompts_llm.leer no captura yaml.YAMLError, y `listar` sí: un archivo que no se puede parsear "
             "da un 500 al leerlo, y al crear una instancia, el error crudo del parser en lugar de un motivo")


@pytest.mark.xfail(strict=True, reason=_YAML_ROTO)
@pytest.mark.parametrize("ruta", ["/prompts/roto", "/prompts/roto/yaml"])
def test_un_yaml_que_no_se_puede_parsear_avisa_al_leerlo(client, yaml_roto, ruta):
    assert client.get(ruta).status_code == 409


@pytest.mark.xfail(strict=True, reason=_YAML_ROTO)
def test_un_yaml_que_no_se_puede_parsear_no_se_usa_en_una_instancia(client, yaml_roto, id_llm):
    respuesta = client.post("/model-instances", json={"id_mdl": id_llm, "name_mi": nombre_unico("llm_roto"),
                                                      "params_mi": _params_llm(yaml_roto)})
    assert respuesta.status_code == 400 and "no es válido" in respuesta.json()["detail"]


def test_un_yaml_que_no_se_puede_parsear_aparece_con_error_en_la_lista(client, yaml_roto):
    roto = next(p for p in client.get("/prompts").json() if p["id"] == yaml_roto)
    assert roto["error"]


def test_un_prompt_en_uso_no_se_borra_y_dice_quien_lo_usa(client, prompt_existente, id_llm):
    nombre = nombre_unico("llm_en_uso")
    id_mi = client.post("/model-instances", json={"id_mdl": id_llm, "name_mi": nombre,
                                                  "params_mi": _params_llm(prompt_existente["id"])}).json()["id_mi"]
    try:
        respuesta = client.delete(f"/prompts/{prompt_existente['id']}")
        assert respuesta.status_code == 409 and nombre in respuesta.json()["detail"]
        listado = next(p for p in client.get("/prompts").json() if p["id"] == prompt_existente["id"])
        assert nombre in listado["instancias"]
    finally:
        client.delete(f"/model-instances/{id_mi}")


def test_crear_un_prompt_basado_en_uno_que_no_existe_da_400(client, prompt_existente):
    respuesta = client.post("/prompts", json={
        "nombre": nombre_unico("Basado"), "estrategia": prompt_existente["estrategia"],
        "fases": prompt_existente["fases"], "basado_en": "no-existe"})
    assert respuesta.status_code == 400 and "basado_en" in respuesta.json()["detail"]


def test_importar_un_prompt(client, prompt_existente):
    texto = client.get(f"/prompts/{prompt_existente['id']}/yaml").text
    nombre = nombre_unico("Importado")
    respuesta = client.post("/prompts/importar", files={
        "archivo": ("p.yaml", texto.replace(prompt_existente["nombre"], nombre).encode())})
    assert respuesta.status_code == 201, respuesta.text
    assert nombre in respuesta.json()["mensaje"]


def test_importar_un_prompt_invalido_dice_por_que(client):
    respuesta = client.post("/prompts/importar", files={"archivo": ("p.yaml", b"nombre: solo esto\n")})
    assert respuesta.status_code == 422 and isinstance(respuesta.json()["detail"], list)


# ── Fechas al revés ──────────────────────────────────────────────────────────

@pytest.mark.parametrize("ruta, extra", [
    ("/mensajes/exportar", {}),
    ("/mensajes/estadisticas/por-anio", {}),
    ("/mensajes/estadisticas/por-red-social", {}),
    ("/mensajes/estadisticas/por-foro", {"id_sm": 1}),
    ("/preprocessing/sandbox/muestreo", {"id_pp": 1}),
])
def test_fechas_al_reves_dan_400(client, ruta, extra):
    respuesta = client.get(ruta, params={"fecha_inicio": "2019-05-01", "fecha_fin": "2019-01-01", **extra})
    assert respuesta.status_code == 400 and "posterior" in respuesta.json()["detail"]


def test_los_mensajes_sin_confianza_van_en_un_tramo_aparte(client, monkeypatch):
    """El snapshot no tiene ninguno: se simula lo que devuelve la base."""
    from lib.db_manager import crud

    monkeypatch.setattr("lib.db_manager.crud.distribucion_probabilidad_idioma", lambda *args: [
        SimpleNamespace(tramo=9, cantidad=3), SimpleNamespace(tramo=crud.TRAMO_SIN_PROBABILIDAD, cantidad=1)])
    cuerpo = client.get("/mensajes/estadisticas/distribucion-probabilidad").json()
    ultimo = cuerpo["tramos"][-1]
    assert cuerpo["total"] == 4
    assert ultimo["tramo"] == crud.TRAMO_SIN_PROBABILIDAD and ultimo["etiqueta"] == "sin confianza guardada"
    assert ultimo["porcentaje"] == 25.0 and ultimo["acumulado_desde"] is None


# ── Jobs y logs ──────────────────────────────────────────────────────────────

@pytest.fixture
def job(client):
    id_sm = next(r["id_sm"] for r in client.get("/social-media").json() if r["name_sm"] == "Reddit")
    respuesta = client.post("/scheduler/jobs", json={"id_sm": id_sm, "service_s": nombre_unico("borde"),
                                                     "enabled_s": False, "window_start_time_s": "04:00:00"})
    assert respuesta.status_code == 201, respuesta.text
    id_schedule = respuesta.json()["id_schedule"]
    yield id_schedule
    client.delete(f"/scheduler/jobs/{id_schedule}")


@pytest.mark.parametrize("estado, motivo", [("RUNNING", "corriendo"), ("ERROR", "ERROR")])
def test_un_job_corriendo_o_caido_no_se_borra(client, job, session, estado, motivo):
    from lib.db_manager.models import Schedule

    def poner(valor):
        session.query(Schedule).filter(Schedule.id_schedule == job).update({Schedule.status_s: valor})
        session.commit()
    poner(estado)
    try:
        respuesta = client.delete(f"/scheduler/jobs/{job}")
        assert respuesta.status_code == 409 and motivo in respuesta.json()["detail"]
    finally:
        poner("READY")


def test_el_reporte_de_salud_se_sirve_si_hubo_una_parada(client, monkeypatch):
    monkeypatch.setattr("lib.joblog.ultimo_diagnostico", lambda: {"motivo": "colgado"})
    assert client.get("/scheduler/salud").json() == {"motivo": "colgado"}


@pytest.fixture
def logs(tmp_path, monkeypatch):
    """Los logs de recolección en una carpeta temporal: `crear("nombre", {...})`."""
    monkeypatch.setattr("lib.joblog.jsonl.LOGS_DIR", tmp_path)
    carpeta = tmp_path / "collection"
    carpeta.mkdir()

    def crear(nombre, *lineas):
        (carpeta / f"{nombre}.jsonl").write_text("".join(json.dumps(l) + "\n" for l in lineas), encoding="utf-8")
    return crear


def test_las_corridas_de_jobs_borrados_se_agrupan_y_las_vivas_no(client, job, logs):
    logs("schedule_777777_20260101_100000")
    logs("schedule_777777_20260102_100000")
    logs(f"schedule_{job}_20260101_100000")     # de un job vivo
    logs("otra_cosa")                           # no es de ningún job
    huerfanas = client.get("/scheduler/logs/huerfanos").json()
    assert [h["id_schedule"] for h in huerfanas] == [777777]
    assert len(huerfanas[0]["corridas"]) == 2


def test_leer_el_log_de_una_corrida(client, logs):
    logs("schedule_5_20260101_100000", {"event": "arranco"})
    respuesta = client.get("/scheduler/jobs/5/logs/schedule_5_20260101_100000")
    assert respuesta.status_code == 200 and respuesta.json()["lineas"][0]["event"] == "arranco"


@pytest.mark.parametrize("nombre, codigo", [
    ("schedule_5_20990101_000000", 404),    # no hay ese archivo
    ("schedule_6_20260101_100000", 404),    # es de otro job
    ("schedule_5_$$$", 400),                # nombre inválido
])
def test_un_log_que_no_se_puede_leer(client, logs, nombre, codigo):
    assert client.get(f"/scheduler/jobs/5/logs/{nombre}").status_code == codigo


# ── Foros, evaluaciones, fichas, pipelines ───────────────────────────────────

def test_editar_un_foro_inexistente_da_404(client):
    assert client.patch("/collection/foros/999999", json={"external_id_f": "x"}).status_code == 404


def test_evaluar_un_run_inexistente_da_404(client):
    assert client.post("/runs/999999/evaluations", json={"id_em": 1}).status_code == 404


def test_la_ficha_de_un_run_sin_terminar_da_409(client, pipeline_limpieza):
    id_r = client.post("/runs", json={"id_pp": pipeline_limpieza, "desc_r": "Sin terminar"}).json()["id_r"]
    try:
        assert client.get(f"/runs/{id_r}/exportar/ficha").status_code == 409
    finally:
        client.post(f"/runs/{id_r}/interrupt")
        client.delete(f"/runs/{id_r}")


def test_importar_una_ficha_invalida_da_400(client):
    respuesta = client.post("/runs-importados", files={"archivo": ("f.json", b'{"version": 999}')})
    assert respuesta.status_code == 400 and "no soportada" in respuesta.json()["detail"]


@pytest.mark.parametrize("metodo, ruta", [("get", "/runs-importados/999999/evaluations"),
                                          ("delete", "/runs-importados/999999")])
def test_un_run_importado_inexistente_da_404(client, metodo, ruta):
    assert getattr(client, metodo)(ruta).status_code == 404


def test_editar_un_pipeline_sin_campos_da_400(client, pipeline_limpieza):
    assert client.patch(f"/preprocessing/pipelines/{pipeline_limpieza}", json={}).status_code == 400


def test_mover_la_ventana_devuelve_lo_que_implica(client, monkeypatch):
    # Sin moverla de verdad: invalidaría las marcas de la base de prueba.
    monkeypatch.setattr("lib.db_manager.crud.avanzar_ventana", lambda *args, **kwargs: {
        "anio": 2027, "cambio": True, "desde": 2026, "forzado": False, "piso_nuevo": None, "mensaje": "Movida"})
    cuerpo = client.put("/collection/config/anio", json={"anio": 2027}).json()
    assert cuerpo == {"anio": 2027, "desde": 2026, "forzado": False, "piso_nuevo": None, "mensaje": "Movida"}


def test_dos_jobs_lejos_uno_del_otro_no_se_pisan(client):
    id_sm = next(r["id_sm"] for r in client.get("/social-media").json() if r["name_sm"] == "Reddit")
    ids = [client.post("/scheduler/jobs", json={"id_sm": id_sm, "service_s": nombre_unico("lejos"), "enabled_s": True,
                                                "window_start_time_s": hora}).json()["id_schedule"]
           for hora in ("05:00:00", "15:00:00")]
    try:
        avisos = client.get("/scheduler/solapamientos").json()
        assert not any(set(a["ids"]) == set(ids) for a in avisos)
    finally:
        for id_schedule in ids:
            client.delete(f"/scheduler/jobs/{id_schedule}")
