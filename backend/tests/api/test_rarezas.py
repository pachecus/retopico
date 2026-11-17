"""Rarezas conocidas de la API: comportamientos que llaman la atención y que **no se
corrigen** en el refactor (ver "Rarezas encontradas" en PLAN_REFACTOR.md).

Cada test fija cómo se comporta hoy, no cómo debería. Si uno falla, el
comportamiento cambió: o fue sin querer (y hay que volver atrás), o alguien decidió
corregir la rareza (y entonces se cambia el test y se tacha de la lista).

El número de cada una es el de esa lista. Las que no están acá no se pueden
observar desde afuera (la 7, los errores sin rollback, que ya no existe), no son de comportamiento
(la 8 y la 9, documentación y código duplicado) o ya tienen su test: la 10 en
`unit/test_modelos_pesados.py`, la 11 en `api/test_contratos.py` y la 12 en
`api/test_caminos_de_error.py`.
"""

import io
import json
import zipfile

import pytest

from conftest import PARAMS_LDA, nombre_unico, params_de_dia

pytestmark = pytest.mark.db


def _zip(archivos: dict) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as zf:
        for nombre, contenido in archivos.items():
            zf.writestr(nombre, contenido)
    return buffer.getvalue()


@pytest.fixture
def entrenamiento_en_el_cluster(client, pipeline_limpieza, id_modelo_lda, dia_chico):
    """Una tarea de entrenamiento del cluster, con su instancia. Se borran al terminar."""
    id_mi = client.post("/model-instances", json={"id_mdl": id_modelo_lda, "name_mi": nombre_unico("rareza"),
                                                  "params_mi": PARAMS_LDA}).json()["id_mi"]
    id_r = client.post("/runs", json={"id_pp": pipeline_limpieza, "id_mi": id_mi, "is_training_r": True,
                                      "for_cluster": True, "params_r": params_de_dia(dia_chico)}).json()["id_r"]
    yield {"id_r": id_r, "id_mi": id_mi}
    assert client.delete(f"/runs/{id_r}").status_code == 200
    assert client.delete(f"/model-instances/{id_mi}").status_code == 200


# ── 2. El error de un segundo entrenamiento sale con el código pegado al detalle ──

def test_rareza_2_el_rechazo_de_un_segundo_entrenamiento_sale_aplanado(client, entrenamiento_en_el_cluster,
                                                                       pipeline_limpieza):
    """`POST /runs` lanza el 400 adentro de su `try`, y el `except Exception` de abajo
    lo vuelve a envolver: el detalle queda con el "400: " adelante."""
    respuesta = client.post("/runs", json={"id_pp": pipeline_limpieza, "id_mi": entrenamiento_en_el_cluster["id_mi"],
                                           "is_training_r": True})
    assert respuesta.status_code == 400
    assert respuesta.json()["detail"] == (
        "400: La instancia de modelo ya posee un entrenamiento previo. Solo se permiten corridas de inferencia.")


def test_rareza_2_los_otros_rechazos_de_post_runs_no_se_aplanan(client, pipeline_limpieza):
    """Los que se validan antes del `try` salen limpios: es lo que hace notar la diferencia."""
    respuesta = client.post("/runs", json={"id_pp": pipeline_limpieza, "params_r": {"prob_min": 2}})
    assert respuesta.json()["detail"] == "prob_min debe estar entre 0.0 y 1.0"


# ── 3. Reintentar acepta más de lo que dice su documentación ─────────────────

def test_rareza_3_reintentar_acepta_una_tarea_interrumpida(client, pipeline_limpieza):
    """La documentación de `crud.reintentar_run` dice que sólo se reintenta una en
    ERROR; el código acepta también INTERRUPTED (así vuelve a la cola una que se sacó)."""
    id_r = client.post("/runs", json={"id_pp": pipeline_limpieza, "desc_r": "Rareza 3"}).json()["id_r"]
    try:
        assert client.post(f"/runs/{id_r}/interrupt").status_code == 200
        assert client.post(f"/runs/{id_r}/reintentar").status_code == 200
        assert client.get(f"/runs/{id_r}").json()["status_r"] == "READY"
        # Y el rechazo, cuando no se puede, nombra los dos estados.
        rechazo = client.post(f"/runs/{id_r}/reintentar")
        assert rechazo.status_code == 409
        assert rechazo.json()["detail"] == (
            f"El run {id_r} está en estado 'READY'; sólo se puede reintentar uno en ERROR o INTERRUPTED")
    finally:
        client.post(f"/runs/{id_r}/interrupt")
        client.delete(f"/runs/{id_r}")


def test_rareza_3_reintentar_una_tarea_del_cluster_la_manda_a_la_cola_local(client, entrenamiento_en_el_cluster):
    """Una tarea del cluster espera su resultado en INTERRUPTED. Como reintentar acepta
    ese estado, la pasa a READY y el orquestador local la tomaría."""
    id_r = entrenamiento_en_el_cluster["id_r"]
    assert client.post(f"/runs/{id_r}/reintentar").status_code == 200
    run = client.get(f"/runs/{id_r}").json()
    assert run["status_r"] == "READY" and run["params_r"]["cluster"] is True
    assert client.post(f"/runs/{id_r}/interrupt").status_code == 200      # para que la fixture la pueda borrar


# ── 4. Los dos imports de un .zip no aceptan lo mismo ────────────────────────

def test_rareza_4_el_modelo_entrenado_no_se_acepta_dentro_de_una_carpeta(client, entrenamiento_en_el_cluster):
    """El import del resultado acepta los archivos en la raíz del zip o dentro de una
    carpeta (ver `test_importaciones.py`). El del modelo entrenado, sólo en la raíz:
    comprimir la carpeta entera, que para el otro anda, acá se rechaza."""
    id_r = entrenamiento_en_el_cluster["id_r"]
    manifiesto = json.dumps({"modelo": {"nombre": "LDA"}, "run": {"id_r": id_r}})
    en_carpeta = _zip({"carpeta/manifest.json": manifiesto, "carpeta/modelo.pkl": b"x"})
    respuesta = client.post(f"/runs/{id_r}/importar/modelo-entrenado", files={"archivo": ("m.zip", en_carpeta)})
    assert respuesta.status_code == 400
    assert respuesta.json()["detail"] == (
        "Al zip le falta manifest.json: tiene que ser el run_<ID>_modelo_entrenado.zip del cluster.")


def test_rareza_4_el_modelo_entrenado_exige_el_run_en_el_manifiesto(client, entrenamiento_en_el_cluster):
    """Otra diferencia: el import del resultado acepta un manifiesto sin `run.id_r`; el
    del modelo entrenado lo exige igual al de la tarea."""
    id_r = entrenamiento_en_el_cluster["id_r"]
    sin_run = _zip({"manifest.json": json.dumps({"modelo": {"nombre": "LDA"}}), "modelo.pkl": b"x"})
    respuesta = client.post(f"/runs/{id_r}/importar/modelo-entrenado", files={"archivo": ("m.zip", sin_run)})
    assert respuesta.status_code == 409
    assert respuesta.json()["detail"] == (
        "No corresponde a esta corrida: el modelo es de 'LDA', entrenado por la corrida None.")


# ── 5. Editar un módulo y editar un modelo tratan distinto un campo en null ──

@pytest.fixture
def modulo(client):
    id_p = client.post("/preprocessing/modules", json={
        "name_p": nombre_unico("rareza"), "version_p": "1.0", "desc_p": "con descripción",
        "params_p": {"modulo": "identity"}}).json()["id_p"]
    yield id_p
    assert client.delete(f"/preprocessing/modules/{id_p}").status_code == 200


@pytest.fixture
def modelo(client):
    id_mdl = client.post("/models", json={"name_mdl": nombre_unico("rareza"), "desc_mdl": "con descripción",
                                          "params_mdl": {}}).json()["id_mdl"]
    yield id_mdl
    assert client.delete(f"/models/{id_mdl}").status_code == 200


def test_rareza_5_un_modulo_no_se_puede_dejar_sin_descripcion(client, modulo):
    """`PATCH /preprocessing/modules` descarta los campos que llegan en null: mandar
    sólo eso es como no mandar nada, y junto con otro campo se ignora."""
    solo_null = client.patch(f"/preprocessing/modules/{modulo}", json={"desc_p": None})
    assert (solo_null.status_code, solo_null.json()["detail"]) == (400, "No se enviaron campos para actualizar")
    assert client.patch(f"/preprocessing/modules/{modulo}", json={"desc_p": None, "version_p": "2.0"}).status_code == 200
    detalle = client.get(f"/preprocessing/modules/{modulo}").json()
    assert (detalle["version_p"], detalle["desc_p"]) == ("2.0", "con descripción")


def test_rareza_5_un_modelo_si_se_puede_dejar_sin_descripcion(client, modelo):
    """`PATCH /models` aplica lo que llega, null incluido."""
    assert client.patch(f"/models/{modelo}", json={"desc_mdl": None}).status_code == 200
    actual = next(m for m in client.get("/models").json() if m["id_mdl"] == modelo)
    assert actual["desc_mdl"] is None
