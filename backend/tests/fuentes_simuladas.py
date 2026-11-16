"""Lo que comparten los tests de los recolectores: una sesión HTTP que responde lo que
se le arma y una corrida sin base.

Se reemplaza lo más abajo posible (el `get` de la sesión), para que el cliente
real haga su trabajo: reintentos, códigos de estado, parseo.
"""

from datetime import datetime

import pytest

# El año 2019, con los bordes en hora uruguaya: como `crud.ventana_del_corpus`.
VENTANA = (datetime(2019, 1, 1, 3), datetime(2020, 1, 1, 3))
ANTES = datetime(2000, 1, 1)   # un plazo ya vencido


class Respuesta:
    """Lo que el cliente lee de un `requests.Response`."""

    def __init__(self, cuerpo="", status=200, headers=None, datos=None):
        self.text = cuerpo
        self.status_code = status
        self.headers = headers or {}
        self._datos = datos

    def json(self):
        if self._datos is None:
            raise ValueError("no es JSON")
        return self._datos


class SesionFalsa:
    """`{url: respuesta}`. Una lista son respuestas sucesivas a la misma URL (para
    probar reintentos) y una excepción se lanza. Una URL sin armar contesta 404."""

    def __init__(self, rutas=None):
        self.rutas = rutas or {}
        self.pedidos = []

    def get(self, url, timeout=None, **_):
        self.pedidos.append(url)
        respuesta = self.rutas.get(url, Respuesta(status=404))
        if isinstance(respuesta, list):
            respuesta = respuesta.pop(0) if len(respuesta) > 1 else respuesta[0]
        if isinstance(respuesta, Exception):
            raise respuesta
        return respuesta


@pytest.fixture
def sin_esperas(monkeypatch):
    """Los reintentos esperan segundos de verdad: acá no."""
    import time
    monkeypatch.setattr(time, "sleep", lambda segundos: None)


@pytest.fixture
def corrida():
    """Una `base.Corrida` sin base, para los adaptadores que sólo leen."""
    from lib.joblog import JobLog
    from lib.collectors import base

    def armar(plazo=None, ventana=VENTANA):
        return base.Corrida(session=None, log=JobLog("tests", "collectors"), ventana=ventana,
                            ventana_cambiada=datetime(2018, 1, 1), plazo=plazo)
    return armar


# ── Las fuentes que no son HTTP plano ────────────────────────────────────────

class _Pedido:
    def __init__(self, resultado):
        self._resultado = resultado

    def execute(self):
        if isinstance(self._resultado, Exception):
            raise self._resultado
        return self._resultado


class _Recurso:
    def __init__(self, api, nombre):
        self._api, self._nombre = api, nombre

    def list(self, **kw):
        self._api.pedidos.append((self._nombre, kw))
        respuesta = self._api.respuestas[self._nombre]
        return _Pedido(respuesta(kw) if callable(respuesta) else respuesta)


class ApiYouTube:
    """Los recursos de la Data API que usa el cliente. `respuestas` es
    `{recurso: respuesta}`, o una función de los parámetros del pedido."""

    def __init__(self, **respuestas):
        self.respuestas = respuestas
        self.pedidos = []

    def __getattr__(self, nombre):
        return lambda: _Recurso(self, nombre)

    def de(self, recurso):
        return [kw for nombre, kw in self.pedidos if nombre == recurso]


class ClienteRedditFalso:
    def __init__(self, posts=(), comentarios=(), por_id=(), nombre="r/uruguay"):
        self._posts, self._comentarios, self._por_id, self._nombre = posts, comentarios, por_id, nombre
        self.pedidos_por_id = []

    def subreddit(self, nombre):
        return self._nombre

    def posts(self, sub, ventana):
        return iter(self._posts)

    def comentarios(self, sub, ventana):
        return iter(self._comentarios)

    def posts_por_id(self, ids):
        self.pedidos_por_id.append(list(ids))
        return iter(self._por_id)

    def metricas(self):
        return {"requests": 3}


class ClienteMvdFalso:
    """Los endpoints del portal, resueltos con diccionarios."""
    pedidos = reintentos = bloqueados = paginas_extra = 0

    def __init__(self, paginas=None, resto=None, fichas=None, fecha=None):
        self._paginas = paginas or {}
        self._resto = resto or {}
        self._fichas = fichas or {}
        self._fecha = fecha or (lambda uc: None)
        self.sondeados = []

    def pagina(self, uc, numero=1):
        valor = self._paginas.get(uc)
        if isinstance(valor, Exception):
            raise valor
        return valor

    def sondear(self, ucs):
        self.sondeados.append(list(ucs))
        return [self._paginas.get(uc) for uc in ucs]

    def resto(self, uc, hasta):
        return self._resto.get(uc, [])

    def fichas(self, ucs):
        return {uc: self._fichas.get(uc, (None, None)) for uc in ucs}

    def fechas(self, ucs):
        return [self._fecha(uc) for uc in ucs]
