"""Configuración común de los tests del frontend.

Las páginas leen de la API de prueba (`api_test`, contra la base de prueba con el
snapshot 2019). Las escrituras no le llegan: la fixture `api` las intercepta y
las guarda, para ver qué mandaría cada formulario sin cambiar nada.
"""

import os

import pytest
import requests

API_DE_PRUEBA = "http://api_test:8404"


def pytest_configure(config):
    if os.getenv("API_BASE_URL") != API_DE_PRUEBA:
        pytest.exit(
            "Los tests del frontend sólo corren contra la API de prueba y API_BASE_URL apunta "
            f"a {os.getenv('API_BASE_URL')!r}. Corrélos con "
            "`docker compose -f docker-compose.test.yml run --rm tests_frontend`.",
            returncode=4,
        )


def leer(endpoint, **params):
    """Una lectura directa de la API de prueba, para armar los casos."""
    respuesta = requests.get(f"{API_DE_PRUEBA}{endpoint}", params=params, timeout=60)
    respuesta.raise_for_status()
    return respuesta.json()


# ── Escrituras interceptadas ─────────────────────────────────────────────────

class _Respuesta:
    """Lo que usa el frontend de un `requests.Response`."""

    def __init__(self, status, cuerpo):
        self.status_code = status
        self._cuerpo = cuerpo
        self.text = str(cuerpo)
        self.content = str(cuerpo).encode()

    def json(self):
        return self._cuerpo

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.exceptions.HTTPError(response=self)


class ApiGrabadora:
    """Deja pasar las lecturas y guarda las escrituras como `(método, ruta, json)`."""

    def __init__(self):
        self.escrituras = []
        self.respuestas = {}  # {(método, ruta): (status, cuerpo)}

    def responder(self, metodo, ruta, cuerpo, status=200):
        self.respuestas[(metodo, ruta)] = (status, cuerpo)

    def _grabar(self, metodo):
        def llamada(url, json=None, **kwargs):
            ruta = url.removeprefix(API_DE_PRUEBA)
            self.escrituras.append((metodo, ruta, json))
            return _Respuesta(*self.respuestas.get((metodo, ruta), (200, {})))
        return llamada

    def de(self, metodo, ruta):
        return [j for m, r, j in self.escrituras if m == metodo and r == ruta]


@pytest.fixture
def api(monkeypatch):
    grabadora = ApiGrabadora()
    for metodo in ("post", "put", "patch", "delete"):
        monkeypatch.setattr(requests, metodo, grabadora._grabar(metodo.upper()))
    # `pages/Pipelines.py` llama a todo con `requests.request(método, ...)`.
    original = requests.request

    def request(metodo, url, **kwargs):
        if metodo.upper() == "GET":
            return original(metodo, url, **kwargs)
        return grabadora._grabar(metodo.upper())(url, **kwargs)
    monkeypatch.setattr(requests, "request", request)
    return grabadora


@pytest.fixture
def api_caida(monkeypatch):
    """Como si la API no estuviera levantada."""
    def sin_conexion(*args, **kwargs):
        raise requests.exceptions.ConnectionError("sin API")
    for metodo in ("get", "post", "put", "patch", "delete", "request"):
        monkeypatch.setattr(requests, metodo, sin_conexion)


# ── Páginas ──────────────────────────────────────────────────────────────────

PAGINAS = ["app.py", "pages/Mensajes.py", "pages/Pipelines.py", "pages/Modelos.py",
           "pages/Prompts.py", "pages/Tareas.py", "pages/Topicos.py", "pages/Grilla.py",
           "pages/Scraping.py", "pages/Snapshots.py"]


@pytest.fixture
def abrir():
    """Abre una página como lo hace el navegador: desde `app.py`.

    Directo no se puede: Streamlit la tomaría como punto de entrada y los
    `page_link("app.py")` de la barra lateral no encontrarían la página.
    """
    import streamlit as st
    from streamlit.testing.v1 import AppTest

    def abrir_pagina(pagina, timeout=120):
        st.cache_data.clear()  # lo cacheado de otro test escondería lo que se prueba
        at = AppTest.from_file("app.py", default_timeout=timeout)
        if pagina != "app.py":
            at.switch_page(pagina)
        return at.run()
    return abrir_pagina


def textos(at):
    """Todo el texto que se ve en la página, para buscar en él."""
    partes = []
    for tipo in ("title", "header", "subheader", "markdown", "caption", "error", "warning",
                 "success", "info"):
        partes += [str(e.value) for e in getattr(at, tipo)]
    partes += [f"{m.label} {m.value}" for m in at.metric]
    return "\n".join(partes)
