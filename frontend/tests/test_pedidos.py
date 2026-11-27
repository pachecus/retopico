"""Qué le pide cada página a la API, y qué muestra cuando la API falla.

Es la referencia de la fase 8 del refactor (un solo cliente, cargadores
compartidos): cambiar cómo se pide no tiene que cambiar qué se pide, con qué
tiempo de espera, ni el mensaje que ve quien usa la página. Para cada página se
guarda:

- `pedidos`: cada pedido al abrirla, en orden: la función de `requests`, el
  método, la ruta, los parámetros y el tiempo de espera.
- Lo que muestra (errores, avisos, excepción) cuando cada pedido de lectura
  falla de cinco formas: sin conexión, vencido, con un error de red cualquiera,
  con una respuesta que no es JSON y con un 422 de validación.

Las rutas llevan `{n}` en lugar de los números (los ids cambian con la base de
prueba) y las fechas cercanas a hoy, su distancia a hoy (`hoy-7`).

Se regenera con `ACTUALIZAR_REFERENCIAS=1`: queda en
`tests/cobertura/referencias/` (lo único escribible del contenedor) y se copia a
`tests/referencias/`.
"""

import json
import os
import re
from datetime import date

import pytest
import requests

from conftest import API_DE_PRUEBA, APP, PAGINAS

pytestmark = pytest.mark.api

AQUI = os.path.dirname(os.path.abspath(__file__))
REFERENCIA = os.path.join(AQUI, "referencias", "pedidos.json")
NUEVA = os.path.join(AQUI, "cobertura", "referencias", "pedidos.json")
ACTUALIZAR = os.getenv("ACTUALIZAR_REFERENCIAS") == "1"

FECHA = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _fecha(valor):
    if isinstance(valor, str) and FECHA.match(valor):
        dias = (date.fromisoformat(valor) - date.today()).days
        if abs(dias) <= 400:
            return f"hoy{dias:+d}"
    return valor


def _params(params):
    if params is None:
        return None
    return {k: [_fecha(x) for x in v] if isinstance(v, (list, tuple)) else _fecha(v)
            for k, v in sorted(dict(params).items())}


def _ruta(url):
    return re.sub(r"/\d+(?=/|$)", "/{n}", url.removeprefix(API_DE_PRUEBA))


class _Falsa:
    """Una respuesta armada a mano: 2xx sin JSON, o un error con su cuerpo."""

    def __init__(self, status, cuerpo=None, json_valido=True):
        self.status_code, self._cuerpo, self._json_valido = status, cuerpo, json_valido
        self.text = "no es json" if not json_valido else json.dumps(cuerpo)
        self.content = self.text.encode()

    def json(self):
        if not self._json_valido:
            raise requests.exceptions.JSONDecodeError("Expecting value", self.text, 0)
        return self._cuerpo

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.exceptions.HTTPError(response=self)


DETALLE_422 = {"detail": [{"type": "value_error", "loc": ["query", "x"], "msg": "Value error, no vale",
                           "input": "y"}]}

FALLAS = {
    "sin_conexion": lambda: (_ for _ in ()).throw(requests.exceptions.ConnectionError("sin API")),
    "vencido": lambda: (_ for _ in ()).throw(requests.exceptions.Timeout("tarde")),
    "error_de_red": lambda: (_ for _ in ()).throw(requests.exceptions.ChunkedEncodingError("cortado")),
    "no_es_json": lambda: _Falsa(200, json_valido=False),
    "validacion": lambda: _Falsa(422, DETALLE_422),
}


@pytest.fixture
def espia(monkeypatch):
    """Graba cada pedido. Las lecturas llegan a la API de prueba, o fallan como diga
    `falla`; las escrituras no llegan (al abrir una página no debería haber)."""
    estado = {"pedidos": [], "falla": None}
    originales = {m: getattr(requests, m) for m in ("get", "post", "put", "patch", "delete", "request")}

    def grabar(funcion, metodo, url, kwargs):
        estado["pedidos"].append({
            "funcion": funcion, "metodo": metodo, "ruta": _ruta(url), "params": _params(kwargs.get("params")),
            "timeout": kwargs.get("timeout"), "stream": kwargs.get("stream", False),
            "json": kwargs.get("json") is not None, "archivos": sorted(kwargs.get("files") or {}),
        })

    def responder(funcion, metodo, url, kwargs):
        grabar(funcion, metodo, url, kwargs)
        if metodo != "GET":
            return _Falsa(200, {})
        if estado["falla"]:
            return FALLAS[estado["falla"]]()
        if funcion == "request":
            return originales["request"](metodo, url, **kwargs)
        return originales["get"](url, **kwargs)

    for metodo in ("get", "post", "put", "patch", "delete"):
        monkeypatch.setattr(requests, metodo,
                            lambda url, _m=metodo, **kw: responder(_m, _m.upper(), url, kw))
    monkeypatch.setattr(requests, "request",
                        lambda metodo, url, **kw: responder("request", metodo.upper(), url, kw))
    return estado


def _abrir(pagina):
    """Como la fixture `abrir`, pero sin exigir que no haya excepción: con algunas
    fallas, la excepción es lo que pasa hoy."""
    import streamlit as st
    from streamlit.testing.v1 import AppTest

    st.cache_data.clear()
    at = AppTest.from_file(APP, default_timeout=120)
    if pagina != "app.py":
        at.switch_page(pagina)
    at.run()
    return at


def _lo_que_muestra(at):
    return {
        "errores": [str(e.value) for e in at.error],
        "avisos": [str(e.value) for e in at.warning],
        "excepcion": sorted({str(e.value).split(":")[0] for e in at.exception}),
    }


@pytest.fixture(scope="module")
def nueva():
    """Lo de esta corrida, que se compara (o se guarda) al final del módulo."""
    datos = {}
    yield datos
    if ACTUALIZAR:
        os.makedirs(os.path.dirname(NUEVA), exist_ok=True)
        with open(NUEVA, "w", encoding="utf-8") as f:
            json.dump(datos, f, ensure_ascii=False, indent=1, sort_keys=True)
            f.write("\n")


def _referencia(pagina):
    if not os.path.exists(REFERENCIA):
        pytest.fail(f"Falta {REFERENCIA}: generala con ACTUALIZAR_REFERENCIAS=1.")
    with open(REFERENCIA, encoding="utf-8") as f:
        return json.load(f).get(pagina)


@pytest.mark.parametrize("pagina", PAGINAS)
def test_lo_que_pide_cada_pagina_al_abrirla(espia, nueva, pagina):
    at = _abrir(pagina)
    assert not at.exception, [e.value for e in at.exception]
    resultado = {"pedidos": espia["pedidos"]}
    nueva.setdefault(pagina, {}).update(resultado)
    if not ACTUALIZAR:
        assert resultado["pedidos"] == _referencia(pagina)["pedidos"]


@pytest.mark.parametrize("falla", list(FALLAS))
@pytest.mark.parametrize("pagina", PAGINAS)
def test_lo_que_muestra_cada_pagina_si_la_api_falla(espia, nueva, pagina, falla):
    espia["falla"] = falla
    resultado = _lo_que_muestra(_abrir(pagina))
    nueva.setdefault(pagina, {})[falla] = resultado
    if not ACTUALIZAR:
        assert resultado == _referencia(pagina)[falla]
