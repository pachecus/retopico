"""YouTube con la API simulada, el registro de recolectores y la detección de idioma."""

from datetime import datetime

import httplib2
import pytest
from googleapiclient.errors import HttpError

from lib.collectors import lang_detect, registro
from lib.collectors.youtube import cliente as youtube


# ── YouTube, con la Data API simulada ────────────────────────────────────────

def _comentario(id_, texto, fecha, respuestas=0, embebidas=()):
    return {"id": id_, "snippet": {
        "topLevelComment": {"snippet": {"textDisplay": texto, "publishedAt": fecha}},
        "totalReplyCount": respuestas}, "replies": {"comments": list(embebidas)}}


def _respuesta(id_, texto, fecha):
    return {"id": id_, "snippet": {"textDisplay": texto, "publishedAt": fecha}}


class _Pedido:
    def __init__(self, resultado):
        self._resultado = resultado

    def execute(self):
        if isinstance(self._resultado, Exception):
            raise self._resultado
        return self._resultado


class _ApiFalsa:
    """Lo mínimo de `googleapiclient` que usa el cliente: páginas por `pageToken`."""

    def __init__(self, hilos, respuestas):
        self._hilos = hilos            # lista de páginas de commentThreads
        self._respuestas = respuestas  # {id del hilo: [respuestas]}
        self.pedidos = []

    def commentThreads(self):
        return self

    def comments(self):
        return _Comentarios(self)

    def list(self, **kw):
        self.pedidos.append(kw)
        pagina = int(kw.get("pageToken") or 0)
        datos = {"items": self._hilos[pagina]}
        if pagina + 1 < len(self._hilos):
            datos["nextPageToken"] = str(pagina + 1)
        return _Pedido(datos)


class _Comentarios:
    def __init__(self, api):
        self._api = api

    def list(self, **kw):
        """Las respuestas de un hilo; si es una excepción, el pedido falla."""
        self._api.pedidos.append(kw)
        respuestas = self._api._respuestas.get(kw["parentId"], [])
        return _Pedido(respuestas if isinstance(respuestas, Exception) else {"items": respuestas})


@pytest.fixture
def cliente_youtube(monkeypatch):
    from lib.joblog import JobLog

    def armar(hilos, respuestas=None, keys=("key",), limite=youtube.CUOTA_POR_KEY):
        api = _ApiFalsa(hilos, respuestas or {})
        monkeypatch.setattr(youtube, "build", lambda *a, **k: api)
        return youtube.ClienteYouTube(list(keys), JobLog("tests", "youtube"), limite=limite), api
    return armar


VENTANA = (datetime(2019, 1, 1, 3), datetime(2020, 1, 1, 3))


def test_youtube_trae_comentarios_y_respuestas_en_la_ventana(cliente_youtube):
    cliente, api = cliente_youtube(
        hilos=[
            [_comentario("h1", "  Buenísimo el video  ", "2019-06-01T12:00:00Z", respuestas=6,
                         embebidas=[_respuesta("r0", "embebida", "2019-06-01T13:00:00Z")]),
             _comentario("h2", "de antes", "2018-06-01T12:00:00Z")],
            # La lista se movió entre páginas: h1 vuelve a salir y no se repite.
            [_comentario("h1", "Buenísimo el video", "2019-06-01T12:00:00Z"),
             _comentario("h3", "otro", "2019-07-01T12:00:00Z")],
        ],
        # h1 declara 6 respuestas y trae 1 embebida: se piden todas aparte.
        respuestas={"h1": [_respuesta("r1", "una respuesta", "2019-06-02T00:00:00Z"),
                           _respuesta("r2", "respuesta vieja", "2018-01-01T00:00:00Z")]},
    )
    lectura = cliente.comentarios("video1", VENTANA)

    assert lectura.final == youtube.COMPLETO and lectura.completo
    assert [texto for texto, _ in lectura.mensajes] == ["Buenísimo el video", "una respuesta", "otro"]
    assert lectura.mensajes[0][1] == datetime(2019, 6, 1, 12, 0)  # UTC sin huso
    # Pide texto plano y no HTML: textDisplay viene sin etiquetas.
    assert all(p["textFormat"] == "plainText" for p in api.pedidos)


def test_youtube_cortar_devuelve_lo_que_lleva(cliente_youtube):
    cliente, _ = cliente_youtube(hilos=[[_comentario("h1", "uno", "2019-06-01T12:00:00Z")],
                                        [_comentario("h2", "dos", "2019-06-01T12:00:00Z")]])
    lectura = cliente.comentarios("video1", VENTANA, cortar=lambda: True)
    assert [t for t, _ in lectura.mensajes] == ["uno"]
    assert lectura.final == youtube.INCOMPLETO and not lectura.completo


def test_youtube_si_fallan_las_respuestas_de_un_hilo_el_video_queda_incompleto(cliente_youtube):
    """Que una respuesta no haya venido no quiere decir que no exista: se guarda lo
    que vino, pero el video no se da por leído."""
    cliente, _ = cliente_youtube(
        hilos=[[_comentario("h1", "uno", "2019-06-01T12:00:00Z", respuestas=8),
                _comentario("h2", "dos", "2019-06-02T12:00:00Z", respuestas=1,
                            embebidas=[_respuesta("r1", "embebida", "2019-06-02T13:00:00Z")])]],
        respuestas={"h1": HttpError(httplib2.Response({"status": 500}), b"{}")},
    )
    lectura = cliente.comentarios("video1", VENTANA)
    assert [t for t, _ in lectura.mensajes] == ["uno", "dos", "embebida"]
    assert lectura.final == youtube.INCOMPLETO


def test_youtube_rota_de_key_y_corta_sin_cuota(cliente_youtube):
    # Una sola página por video: cada llamada cuesta 1 unidad.
    cliente, _ = cliente_youtube(hilos=[[]], keys=("a", "b"), limite=2)
    for _ in range(4):
        cliente.comentarios("v", VENTANA)
    assert cliente.usada == 4
    with pytest.raises(youtube.CuotaSinKeys):
        cliente.comentarios("v", VENTANA)


def test_youtube_lee_las_keys_numeradas_hasta_el_primer_hueco(monkeypatch):
    for n in range(1, 10):
        monkeypatch.delenv(f"YT_API_KEY_{n}", raising=False)
    with pytest.raises(RuntimeError, match="YT_API_KEY"):
        youtube.leer_keys()
    monkeypatch.setenv("YT_API_KEY_1", "uno")
    monkeypatch.setenv("YT_API_KEY_2", "dos")
    monkeypatch.setenv("YT_API_KEY_4", "cuatro")  # sin la 3, no se lee
    assert youtube.leer_keys() == ["uno", "dos"]


# ── Registro ─────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("red", ["Youtube", "GameOver Uruguay", "Reddit", "UruguayMilitaria",
                                 "Montevideo Portal", "Forobolso"])
def test_cada_red_de_la_base_tiene_recolector(red):
    assert callable(registro.obtener(red))


def test_registro_ignora_mayusculas_y_rechaza_lo_que_no_conoce():
    assert registro.obtener("  REDDIT ") is registro.obtener("reddit")
    with pytest.raises(registro.RecolectorNoRegistrado):
        registro.obtener("Facebook")


# ── Idioma ───────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("texto, idioma", [
    ("Hoy fuimos al estadio con los gurises y estuvo bárbaro el partido", "es"),
    ("The match yesterday was amazing and the crowd was singing all night", "en"),
    ("Hoje fomos ao estádio e o jogo foi muito bom, a torcida cantou", "pt"),
])
def test_detecta_el_idioma_con_su_probabilidad(texto, idioma):
    detectado, probabilidad = lang_detect.detectar(texto)
    assert detectado == idioma and 0.5 < probabilidad <= 1


@pytest.mark.parametrize("texto", ["", "   ", None])
def test_sin_texto_no_inventa_un_idioma(texto):
    assert lang_detect.detectar(texto) == (None, None)


def test_el_clasificador_esta_disponible():
    assert lang_detect.disponible() == (True, None)
