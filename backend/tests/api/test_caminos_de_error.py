"""Qué contesta cada endpoint de escritura cuando su llamada a `crud` falla.

Casi todos envuelven la escritura en un `try` que traduce la excepción a un código:
lo que no se esperaba (se cortó la base) a 400, un `ValueError` a 400 o 409 según el
endpoint, y un `LookupError` a 404 sólo en los que lo atrapan. Con la base andando
esas ramas no se recorren, así que acá se fuerza la falla: se reemplaza la función
de `crud` por una que lanza, y se fija el código y el detalle de cada caso.

La tabla es el contrato a conservar si ese manejo se centraliza. Lo que un endpoint
no atrapa sale como excepción (un 500 en producción): también queda fijado.
"""

import json

import pytest

from conftest import PARAMS_LDA, nombre_unico
from lib.db_manager import crud

pytestmark = pytest.mark.db

CORTE = RuntimeError("se cortó la base")
REGLA = ValueError("eso no se puede")
FALTA = LookupError("eso no existe")

# Lo que hace el `except Exception` que repiten casi todos.
GENERICO = (400, "se cortó la base")
# No lo atrapa nadie: sale como excepción.
PROPAGA = "propaga"


def _caso(metodo, ruta, funcion, cuerpo=None, regla=(400, "eso no se puede"), falta=(400, "eso no existe"),
          corte=GENERICO, **extra):
    """Un endpoint, la función de `crud` que se hace fallar y qué contesta con cada
    excepción. Por defecto, lo del `except Exception`: 400 con el texto del error."""
    return pytest.param({"metodo": metodo, "ruta": ruta, "funcion": funcion, "cuerpo": cuerpo,
                         "esperado": {"corte": corte, "regla": regla, "falta": falta}, **extra},
                        id=f"{metodo} {ruta}")


NO_ENCONTRADO = (404, "eso no existe")
CONFLICTO = (409, "eso no se puede")

CASOS = [
    _caso("patch", "/social-media/1", "cambiar_estado_social_media", {"enabled_sm": False}, falta=NO_ENCONTRADO),
    _caso("post", "/models", "crear_modelo", {"name_mdl": "x", "params_mdl": {}}),
    _caso("patch", "/models/1", "actualizar_modelo", {"desc_mdl": "x"}),
    _caso("delete", "/models/1", "eliminar_modelo"),
    _caso("post", "/model-instances", "crear_model_instance",
          {"id_mdl": "{id_modelo_lda}", "name_mi": "x", "params_mi": PARAMS_LDA}),
    _caso("patch", "/model-instances/{instancia}", "modificar_model_instance", {"name_mi": "x"}),
    _caso("delete", "/model-instances/1", "borrar_model_instance"),
    _caso("post", "/scheduler/jobs", "crear_schedule",
          {"id_sm": 1, "service_s": "x", "enabled_s": False, "window_start_time_s": "04:00:00"}),
    _caso("patch", "/scheduler/jobs/1", "actualizar_schedule", {"enabled_s": False}),
    _caso("delete", "/scheduler/jobs/1", "borrar_schedule", regla=CONFLICTO, falta=NO_ENCONTRADO),
    _caso("post", "/scheduler/reactivar", "reactivar_todos"),
    _caso("put", "/collection/config/anio", "avanzar_ventana", {"anio": 2027}, regla=CONFLICTO),
    _caso("post", "/collection/foros", "crear_foro", {"id_sm": 1, "external_id_f": "x"}),
    _caso("patch", "/collection/foros/1", "actualizar_identificador", {"external_id_f": "x"}, falta=NO_ENCONTRADO),
    _caso("delete", "/collection/foros/1", "borrar_foro", regla=CONFLICTO, falta=NO_ENCONTRADO),
    _caso("post", "/snapshots", "crear_snapshot", {"name_ss": "x"}),
    _caso("post", "/runs", "crear_run", {"id_pp": 1}),
    _caso("post", "/runs/1/reintentar", "reintentar_run", regla=CONFLICTO),
    _caso("delete", "/runs/1", "delete_run", regla=CONFLICTO, falta=NO_ENCONTRADO),
    _caso("post", "/runs/{run_terminado}/evaluations", "enqueue_evaluation", {"id_em": "{metodo}"}, regla=CONFLICTO),
    _caso("post", "/preprocessing/modules", "crear_modulo_preprocesamiento", {"name_p": "x", "version_p": "1.0"}),
    _caso("patch", "/preprocessing/modules/1", "actualizar_modulo_preprocesamiento", {"desc_p": "x"}),
    _caso("delete", "/preprocessing/modules/1", "eliminar_modulo_preprocesamiento", regla=CONFLICTO),
    _caso("post", "/preprocessing/pipelines", "crear_pipeline", {"name_pp": "x"}),
    _caso("patch", "/preprocessing/pipelines/1", "actualizar_pipeline", {"desc_pp": "x"}),
    _caso("delete", "/preprocessing/pipelines/1", "eliminar_pipeline", regla=CONFLICTO),
    _caso("put", "/preprocessing/pipelines/1/sequence", "reemplazar_secuencia_pipeline", {"secuencia": []}),
    _caso("post", "/evolucion/series", "crear_run", {
        "inicio": "2019-03-01", "fin": "2019-03-06", "nombre": "x", "id_mdl": "{id_modelo_lda}",
        "params_mi": PARAMS_LDA, "id_pp": 1}),
    # Los que no tienen `except Exception`: lo inesperado sale como excepción.
    _caso("post", "/runs-importados", "import_run_ficha", falta=PROPAGA, corte=PROPAGA, archivo=b"{}"),
    _caso("delete", "/runs-importados/1", "delete_imported_run", regla=PROPAGA, falta=NO_ENCONTRADO, corte=PROPAGA),
    _caso("post", "/runs/{run_terminado}/interrupt", "interrupt_run", regla=PROPAGA, falta=PROPAGA, corte=PROPAGA),
]

EXCEPCIONES = {"corte": CORTE, "regla": REGLA, "falta": FALTA}


@pytest.fixture(scope="module")
def instancia(client, id_modelo_lda):
    """Una instancia que existe: el PATCH la busca antes de llamar a `crud`."""
    id_mi = client.post("/model-instances", json={"id_mdl": id_modelo_lda, "name_mi": nombre_unico("errores"),
                                                  "params_mi": PARAMS_LDA}).json()["id_mi"]
    yield id_mi
    assert client.delete(f"/model-instances/{id_mi}").status_code == 200


@pytest.fixture
def valores(request, client, id_modelo_lda):
    """Lo que hay que poner en las rutas y los cuerpos: se pide sólo lo que el caso usa,
    para no correr el run de punta a punta en un caso que no lo necesita."""
    def resolver(texto):
        if not isinstance(texto, str) or "{" not in texto:
            return texto
        nombre = texto[texto.index("{") + 1:texto.index("}")]
        if nombre == "id_modelo_lda":
            valor = id_modelo_lda
        elif nombre == "metodo":
            valor = client.get("/evaluation-methods").json()[0]["id_em"]
        elif nombre == "run_terminado":
            valor = request.getfixturevalue("run_terminado")["id_r"]
        else:
            valor = request.getfixturevalue(nombre)
        return valor if texto == "{" + nombre + "}" else texto.replace("{" + nombre + "}", str(valor))
    return resolver


def _pedir(client, caso, valores):
    ruta = valores(caso["ruta"])
    if "archivo" in caso:
        return client.request(caso["metodo"], ruta, files={"archivo": ("f.json", caso["archivo"])})
    cuerpo = {k: valores(v) for k, v in caso["cuerpo"].items()} if caso["cuerpo"] is not None else None
    return client.request(caso["metodo"], ruta, json=cuerpo)


@pytest.mark.parametrize("cual", ["corte", "regla", "falta"])
@pytest.mark.parametrize("caso", CASOS)
def test_lo_que_contesta_cada_endpoint_cuando_crud_falla(client, monkeypatch, valores, caso, cual):
    esperado = caso["esperado"][cual]
    excepcion = EXCEPCIONES[cual]
    # Lo que el caso necesita de la base se resuelve antes de romper `crud`.
    valores(caso["ruta"])
    for valor in (caso["cuerpo"] or {}).values():
        valores(valor)

    def falla(*args, **kwargs):
        raise excepcion
    with monkeypatch.context() as parche:
        parche.setattr(crud, caso["funcion"], falla)
        if esperado == PROPAGA:
            with pytest.raises(type(excepcion), match=str(excepcion)):
                _pedir(client, caso, valores)
            return
        respuesta = _pedir(client, caso, valores)
    assert (respuesta.status_code, respuesta.json()["detail"]) == esperado, respuesta.text


def test_la_ficha_que_choca_con_una_propia_da_409(client, monkeypatch):
    def falla(*args, **kwargs):
        raise crud.FichaConflict("ya está")
    monkeypatch.setattr(crud, "import_run_ficha", falla)
    respuesta = client.post("/runs-importados", files={"archivo": ("f.json", b"{}")})
    assert (respuesta.status_code, respuesta.json()["detail"]) == (409, "ya está")


@pytest.mark.parametrize("excepcion, esperado", [
    (LookupError("eso no existe"), (404, "eso no existe")),
    (ValueError("eso no se puede"), (400, "eso no se puede")),
])
def test_el_analisis_de_la_evolucion_traduce_lo_que_no_encuentra(client, monkeypatch, excepcion, esperado):
    def falla(*args, **kwargs):
        raise excepcion
    monkeypatch.setattr("lib.topic_evolution.reporte.armar_reporte", falla)
    respuesta = client.post("/evolucion/analizar", json={"runs": [1, 2]})
    assert (respuesta.status_code, respuesta.json()["detail"]) == esperado


def test_un_error_inesperado_al_analizar_la_evolucion_no_se_atrapa(client, monkeypatch):
    def falla(*args, **kwargs):
        raise CORTE
    monkeypatch.setattr("lib.topic_evolution.reporte.armar_reporte", falla)
    with pytest.raises(RuntimeError, match="se cortó la base"):
        client.post("/evolucion/analizar", json={"runs": [1, 2]})


# ── Si falla el commit, no queda nada ────────────────────────────────────────

def _nombres(client, ruta, campo):
    return {fila[campo] for fila in client.get(ruta).json()}


ALTAS = [
    pytest.param("/models", lambda n, v: {"name_mdl": n, "params_mdl": {}}, "/models", "name_mdl", id="modelo"),
    pytest.param("/model-instances", lambda n, v: {"id_mdl": v["id_mdl"], "name_mi": n, "params_mi": PARAMS_LDA},
                 "/model-instances", "name_mi", id="instancia"),
    pytest.param("/scheduler/jobs", lambda n, v: {"id_sm": v["id_sm"], "service_s": n, "enabled_s": False,
                                                 "window_start_time_s": "04:00:00"},
                 "/scheduler/jobs", "service_s", id="job"),
    pytest.param("/preprocessing/modules", lambda n, v: {"name_p": n, "version_p": "1.0", "params_p": {"modulo": "identity"}},
                 "/preprocessing/modules", "name_p", id="módulo"),
    pytest.param("/preprocessing/pipelines", lambda n, v: {"name_pp": n}, "/preprocessing/pipelines", "name_pp",
                 id="pipeline"),
    pytest.param("/collection/foros", lambda n, v: {"id_sm": v["id_sm"], "external_id_f": n},
                 "/collection/foros", "external_id_f", id="foro"),
    pytest.param("/snapshots", lambda n, v: {"name_ss": n}, "/snapshots", "name_ss", id="snapshot"),
    pytest.param("/runs", lambda n, v: {"id_pp": v["id_pp"], "desc_r": n}, "/runs", "desc_r", id="run"),
]


@pytest.mark.parametrize("ruta, cuerpo, listado, campo", ALTAS)
def test_si_falla_el_commit_de_un_alta_contesta_400_y_no_queda_nada(
        client, monkeypatch, pipeline_limpieza, id_modelo_lda, ruta, cuerpo, listado, campo):
    from sqlalchemy.orm import Session

    nombre = nombre_unico("sin_commit")
    id_sm = next(r["id_sm"] for r in client.get("/social-media").json() if r["name_sm"] == "Reddit")
    pedido = cuerpo(nombre, {"id_mdl": id_modelo_lda, "id_sm": id_sm, "id_pp": pipeline_limpieza})

    def falla(self):
        raise CORTE
    with monkeypatch.context() as parche:
        parche.setattr(Session, "commit", falla)
        respuesta = client.post(ruta, json=pedido)
    assert (respuesta.status_code, respuesta.json()["detail"]) == GENERICO, respuesta.text
    assert nombre not in _nombres(client, listado, campo)
    # Y el mismo pedido, con la base andando, entra: no quedó nada trabado.
    creado = client.post(ruta, json=pedido)
    assert creado.status_code == 201, creado.text
    assert nombre in _nombres(client, listado, campo)
    _borrar(client, ruta, creado.json())


def _borrar(client, ruta, creado):
    """Saca lo que el test creó, donde la API lo deja. Un snapshot no se puede borrar."""
    clave = {"/models": "id_mdl", "/model-instances": "id_mi", "/scheduler/jobs": "id_schedule",
             "/preprocessing/modules": "id_p", "/preprocessing/pipelines": "id_pp", "/collection/foros": "id_f",
             "/runs": "id_r"}.get(ruta)
    if clave is None:
        return
    if ruta == "/runs":
        client.post(f"/runs/{creado[clave]}/interrupt")
    assert client.delete(f"{ruta}/{creado[clave]}").status_code == 200
