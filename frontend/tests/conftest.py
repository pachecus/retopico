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
    """Deja pasar las lecturas y guarda las escrituras como `(método, ruta, json)`.

    `responder` arma la respuesta de una escritura o, con "GET", reemplaza una
    lectura: para probar un caso que los datos del 2019 no tienen.
    """

    def __init__(self):
        self.escrituras = []
        self.parametros = {}  # {ruta: params de la última lectura simulada}
        self.respuestas = {}  # {(método, ruta): (status, cuerpo)}
        self.efectos = {}     # {(método, ruta): función a correr después de esa escritura}

    def responder(self, metodo, ruta, cuerpo, status=200):
        self.respuestas[(metodo, ruta)] = (status, cuerpo)

    def despues_de(self, metodo, ruta, efecto):
        """Para lo que la escritura cambia en las lecturas. Hace falta si la página
        relee y decide de nuevo: sin esto, volvería a escribir para siempre."""
        self.efectos[(metodo, ruta)] = efecto

    def _grabar(self, metodo):
        def llamada(url, json=None, **kwargs):
            ruta = url.removeprefix(API_DE_PRUEBA)
            self.escrituras.append((metodo, ruta, json))
            self.efectos.get((metodo, ruta), lambda: None)()
            return _Respuesta(*self.respuestas.get((metodo, ruta), (200, {})))
        return llamada

    def de(self, metodo, ruta):
        return [j for m, r, j in self.escrituras if m == metodo and r == ruta]


@pytest.fixture
def api(monkeypatch):
    grabadora = ApiGrabadora()
    for metodo in ("post", "put", "patch", "delete"):
        monkeypatch.setattr(requests, metodo, grabadora._grabar(metodo.upper()))
    lectura = requests.get

    def get(url, **kwargs):
        ruta = url.removeprefix(API_DE_PRUEBA)
        simulada = grabadora.respuestas.get(("GET", ruta))
        if simulada:
            grabadora.parametros[ruta] = kwargs.get("params")
            return _Respuesta(*simulada)
        return lectura(url, **kwargs)
    monkeypatch.setattr(requests, "get", get)
    # `pages/Pipelines.py` llama a todo con `requests.request(método, ...)`.
    original = requests.request

    def request(metodo, url, **kwargs):
        if metodo.upper() == "GET":
            ruta = url.removeprefix(API_DE_PRUEBA)
            simulada = grabadora.respuestas.get(("GET", ruta))
            if simulada:
                grabadora.parametros[ruta] = kwargs.get("params")
                return _Respuesta(*simulada)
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

APP = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app.py")

PAGINAS = ["app.py", "pages/Dashboard.py", "pages/Mensajes.py", "pages/Pipelines.py",
           "pages/Modelos.py", "pages/Prompts.py", "pages/Tareas.py", "pages/Topicos.py",
           "pages/Grilla.py", "pages/Recoleccion.py", "pages/Snapshots.py", "pages/Comparar.py",
           "pages/Evolucion.py"]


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
        # Con ruta absoluta: una relativa, AppTest la resuelve contra este archivo.
        at = AppTest.from_file(APP, default_timeout=timeout)
        if pagina != "app.py":
            at.switch_page(pagina)
        at.run()
        # AppTest guarda la excepción y sigue: sin esto, un test puede pasar sobre una
        # página que se cortó a la mitad.
        assert not at.exception, [e.value for e in at.exception]
        return at
    return abrir_pagina


def textos(at):
    """Todo el texto que se ve en la página, para buscar en él."""
    partes = []
    for tipo in ("title", "header", "subheader", "markdown", "caption", "error", "warning",
                 "success", "info"):
        partes += [str(e.value) for e in getattr(at, tipo)]
    partes += [f"{m.label} {m.value}" for m in at.metric]
    return "\n".join(partes)


def _primero(widgets, etiqueta, que, condicion=lambda w: True):
    """El primer widget con esa etiqueta. Si no está, el error dice cuáles hay: un
    `StopIteration` solo no deja ver que la etiqueta cambió."""
    for w in widgets:
        if w.label == etiqueta and condicion(w):
            return w
    raise AssertionError(f"No hay {que} «{etiqueta}». Hay: {sorted({w.label for w in widgets})}")


def boton(at, etiqueta):
    """El primer botón con esa etiqueta. Para los que tienen clave, `at.button(key=...)`.
    La etiqueta va sin el ícono, que es aparte (`icon=`)."""
    return _primero(at.button, etiqueta, "botón")


def boton_sin_clave(at, etiqueta):
    """Para las etiquetas repetidas en la página, donde una sola no tiene clave."""
    return _primero(at.button, etiqueta, "botón sin clave", lambda b: not b.key)


def campo(at, etiqueta):
    return _primero([*at.text_input, *at.text_area], etiqueta, "campo")


def abrir_bloque(at, key, valor=True):
    """Abre una pestaña (`valor` es su etiqueta) o un expander (`True`) con
    `on_change="rerun"`. Cerrados, la página no arma lo de adentro (`.open`), y
    AppTest no tiene cómo hacer click en ellos: se elige por su key."""
    at.session_state[key] = valor
    at.run()
    assert not at.exception, [e.value for e in at.exception]
    return at


@pytest.fixture
def orden_de_dibujo(monkeypatch):
    """`["success: ...", "rerun"]`: en qué orden se pidieron. Lo dibujado antes de
    `st.rerun` no se llega a ver en el navegador, pero en AppTest sigue en el árbol:
    `at.success` y `at.toast` no alcanzan para comprobar que un mensaje se vea."""
    import streamlit as st

    eventos = []
    success, toast, rerun = st.success, st.toast, st.rerun

    def espiar_success(texto, **kwargs):
        eventos.append(f"success: {texto}")
        return success(texto, **kwargs)

    def espiar_toast(texto, **kwargs):
        eventos.append(f"toast: {texto}")
        return toast(texto, **kwargs)

    def espiar_rerun(*args, **kwargs):
        eventos.append("rerun")
        return rerun(*args, **kwargs)
    monkeypatch.setattr(st, "success", espiar_success)
    monkeypatch.setattr(st, "toast", espiar_toast)
    monkeypatch.setattr(st, "rerun", espiar_rerun)
    return eventos


class ArchivoSubido:
    """Lo que devuelve `st.file_uploader`."""
    name = "archivo.bin"

    def getvalue(self):
        return b"contenido"


@pytest.fixture
def archivo_subido(monkeypatch):
    """AppTest no sabe subir archivos: el selector vuelve siempre con uno elegido."""
    import streamlit as st
    monkeypatch.setattr(st, "file_uploader", lambda *a, **k: ArchivoSubido())
