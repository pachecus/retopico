"""Cómo recorren la fuente YouTube, Reddit y Montevideo Portal, con la fuente
simulada: la Data API, Arctic Shift y los dumps, y los endpoints del portal.

Igual que en `test_collectors_foros.py`: se prueba lo que perdería mensajes sin
avisar (paginación, ventana, cuota, cortes), no el tratamiento del texto.
"""

import io
import json
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime

import httplib2
import pytest
from googleapiclient.errors import HttpError

from fuentes_simuladas import (  # noqa: F401
    ANTES, VENTANA, ApiYouTube, ClienteMvdFalso, ClienteRedditFalso, corrida, sin_esperas,
)
from lib.joblog import JobLog
from lib.collectors import base
from lib.collectors.montevideoportal import adaptador as mvd_adaptador
from lib.collectors.montevideoportal import cliente as mvd
from lib.collectors.reddit import adaptador as rd_adaptador
from lib.collectors.reddit import cliente as rd
from lib.collectors.reddit import cliente_api, cliente_dump
from lib.collectors.youtube import adaptador as yt_adaptador
from lib.collectors.youtube import cliente as yt

pytestmark = pytest.mark.usefixtures("sin_esperas")

LOG = JobLog("tests", "collectors_apis")


# ── YouTube ──────────────────────────────────────────────────────────────────

def http_error(status, motivo):
    """Un error de la Data API con el cuerpo que manda Google: el cliente distingue
    la cuota de los comentarios desactivados por `errors[0].reason`, no por el texto."""
    return HttpError(httplib2.Response({"status": status}), json.dumps({"error": {
        "code": status, "message": motivo, "errors": [{"reason": motivo}]}}).encode())


@pytest.fixture
def youtube(monkeypatch, corrida):
    def armar(api, plazo=None, keys=("a",), limite=yt.CUOTA_POR_KEY):
        monkeypatch.setattr(yt, "build", lambda *a, **k: api)
        cliente = yt.ClienteYouTube(list(keys), LOG, limite=limite)
        return yt_adaptador.AdaptadorYouTube(cliente, corrida(plazo))
    return armar


CANAL = {"items": [{"snippet": {"title": "Canal de prueba"},
                    "contentDetails": {"relatedPlaylists": {"uploads": "UU1"}}}]}
FORO_YT = base.Foro(1, "@canal", "Sin nombre")


def _video(vid, publicado):
    return {"snippet": {"publishedAt": publicado, "title": f"Video {vid}", "resourceId": {"videoId": vid}}}


def test_youtube_resuelve_por_handle_o_por_id(youtube):
    api = ApiYouTube(channels=CANAL)
    adaptador = youtube(api)
    assert adaptador.resolver(FORO_YT).nombre == "Canal de prueba"
    assert adaptador.resolver(FORO_YT._replace(external_id="UCabc")).nombre == "Canal de prueba"
    assert api.de("channels")[0]["forHandle"] == "canal"
    assert api.de("channels")[1]["id"] == "UCabc"


@pytest.mark.parametrize("respuesta", [{"items": []}, http_error(404, "no existe")])
def test_youtube_canal_que_no_se_puede_resolver(youtube, respuesta):
    assert youtube(ApiYouTube(channels=respuesta)).resolver(FORO_YT) is None


def test_youtube_sin_cuota_al_resolver_interrumpe_en_vez_de_fallar(youtube):
    adaptador = youtube(ApiYouTube(channels=CANAL), limite=0)
    assert adaptador.resolver(FORO_YT) is None
    assert isinstance(adaptador._corrida.corte, base.CuotaAgotada)


def _adaptador_con_catalogo(youtube, api, **kw):
    adaptador = youtube(api, **kw)
    adaptador._playlists[FORO_YT.external_id] = "UU1"
    return adaptador


def test_youtube_catalogo_con_el_conteo_como_revision(youtube):
    api = ApiYouTube(
        playlistItems={"items": [_video("v1", "2018-05-01T12:00:00Z"), _video("v2", "2019-05-01T12:00:00Z"),
                                 _video("sin_conteo", "2019-05-02T12:00:00Z"),
                                 _video("futuro", "2021-05-01T12:00:00Z")]},
        videos={"items": [{"id": "v1", "statistics": {"commentCount": "7"}},
                          {"id": "v2", "statistics": {}}]})
    hilos = list(_adaptador_con_catalogo(youtube, api).hilos(FORO_YT))
    # El anterior a la ventana se mira: un video viejo puede recibir comentarios.
    # El posterior no: un comentario no puede ser anterior a su video.
    assert [h.external_id for h in hilos] == ["v1", "v2", "sin_conteo"]
    assert [h.revision for h in hilos] == ["7", "0", None]
    assert "futuro" not in api.de("videos")[0]["id"]


def test_youtube_catalogo_pagina_y_no_pide_conteos_de_una_pagina_descartada(youtube):
    def paginas(kw):
        if kw.get("pageToken"):
            return {"items": [_video("v1", "2019-05-01T12:00:00Z")]}
        return {"items": [_video("futuro", "2021-05-01T12:00:00Z")], "nextPageToken": "2"}
    api = ApiYouTube(playlistItems=paginas, videos={"items": []})
    assert [h.external_id for h in _adaptador_con_catalogo(youtube, api).hilos(FORO_YT)] == ["v1"]
    assert len(api.de("videos")) == 1


def test_youtube_sin_conteos_el_hilo_igual_entra_sin_revision(youtube):
    api = ApiYouTube(playlistItems={"items": [_video("v1", "2019-05-01T12:00:00Z")]},
                     videos=http_error(500, "error"))
    assert [h.revision for h in _adaptador_con_catalogo(youtube, api).hilos(FORO_YT)] == [None]


def test_youtube_sin_cuota_en_el_catalogo_corta_la_caminata(youtube):
    adaptador = _adaptador_con_catalogo(youtube, ApiYouTube(playlistItems={"items": []}), limite=0)
    assert list(adaptador.hilos(FORO_YT)) == []
    assert isinstance(adaptador._corrida.corte, base.CuotaAgotada)


HILO_YT = base.Hilo("v1", "Video")


RANGO = (datetime(2019, 1, 1, 3), datetime(2021, 1, 1, 3))


@pytest.mark.parametrize("error", [http_error(403, "commentsDisabled"), http_error(404, "videoNotFound")])
def test_youtube_comentarios_desactivados_o_video_borrado_son_un_final_legitimo(youtube, error):
    adaptador = youtube(ApiYouTube(commentThreads=error))
    assert adaptador.mensajes(HILO_YT, VENTANA) == ([], True)
    # Con rango, el guardado reconcilia sin freno: vacío es la respuesta, no una falla.
    adaptador.rango = RANGO
    adaptador.mensajes(HILO_YT, VENTANA)
    assert adaptador.guardado(HILO_YT) == {"rango": RANGO, "forzar": True}


@pytest.mark.parametrize("error", [
    http_error(500, "backendError"),
    http_error(403, "forbidden"),         # el mismo 403 que la cuota, con otro motivo
    http_error(404, "otraCosa"),          # un 404 sólo es un final si dice videoNotFound
    HttpError(httplib2.Response({"status": 403}), b"sin cuerpo JSON"),
])
def test_youtube_otro_error_deja_el_video_incompleto(youtube, error):
    adaptador = youtube(ApiYouTube(commentThreads=error))
    assert adaptador.mensajes(HILO_YT, VENTANA) == ([], False)
    adaptador.rango = RANGO
    adaptador.mensajes(HILO_YT, VENTANA)
    assert adaptador.guardado(HILO_YT) == {"rango": RANGO, "forzar": False}


def test_youtube_sin_rango_el_guardado_es_el_de_siempre(youtube):
    adaptador = youtube(ApiYouTube(commentThreads=http_error(403, "commentsDisabled")))
    adaptador.mensajes(HILO_YT, VENTANA)
    assert adaptador.guardado(HILO_YT) == {}


def test_youtube_con_rango_lee_los_anios_recolectados_y_no_la_ventana(youtube):
    api = ApiYouTube(commentThreads={"items": [
        {"id": "h1", "snippet": {"topLevelComment": {"snippet": {
            "textDisplay": "de 2020", "publishedAt": "2020-06-01T12:00:00Z"}}, "totalReplyCount": 0}}]})
    adaptador = youtube(api)
    assert adaptador.mensajes(HILO_YT, VENTANA) == ([], True)        # fuera de la ventana 2019
    adaptador.rango = RANGO
    assert adaptador.mensajes(HILO_YT, VENTANA) == ([("de 2020", datetime(2020, 6, 1, 12))], True)


def test_youtube_cuota_de_google_rota_a_la_otra_key(youtube):
    """Nuestro contador arranca en cero, pero el de Google es por día."""
    respuestas = [http_error(403, "quotaExceeded"), {"items": []}]
    adaptador = youtube(ApiYouTube(commentThreads=lambda kw: respuestas.pop(0)), keys=("a", "b"))
    assert adaptador.mensajes(HILO_YT, VENTANA) == ([], True)
    assert adaptador._cli._i == 1


def test_youtube_sin_presupuesto_propio_guarda_lo_que_hay_y_pide_el_corte(youtube):
    adaptador = youtube(ApiYouTube(commentThreads={"items": []}), limite=0)
    assert adaptador.mensajes(HILO_YT, VENTANA) == ([], False)
    assert isinstance(adaptador._corrida.corte, base.CuotaAgotada)


def test_youtube_cuota_de_google_en_la_ultima_key_deja_el_video_incompleto(youtube):
    """No se confunde con comentarios desactivados: el video se vuelve a pedir."""
    adaptador = youtube(ApiYouTube(commentThreads=http_error(403, "quotaExceeded")))
    assert adaptador.mensajes(HILO_YT, VENTANA) == ([], False)


def test_youtube_un_error_de_red_se_reintenta(youtube):
    respuestas = [OSError("timeout"), {"items": []}]
    adaptador = youtube(ApiYouTube(commentThreads=lambda kw: respuestas.pop(0)))
    assert adaptador.mensajes(HILO_YT, VENTANA) == ([], True)


def test_youtube_paginas_de_respuestas(youtube):
    def respuestas(kw):
        if kw.get("pageToken"):
            return {"items": [{"id": "r2", "snippet": {"textDisplay": "dos", "publishedAt": "2019-06-02T00:00:00Z"}}]}
        return {"items": [{"id": "r1", "snippet": {"textDisplay": "uno", "publishedAt": "2019-06-02T00:00:00Z"}}],
                "nextPageToken": "2"}
    api = ApiYouTube(comments=respuestas, commentThreads={"items": [{
        "id": "h1", "snippet": {"totalReplyCount": 2, "topLevelComment": {"snippet": {
            "textDisplay": "tope", "publishedAt": "2019-06-01T00:00:00Z"}}}}]})
    mensajes, completo = youtube(api).mensajes(HILO_YT, VENTANA)
    assert [t for t, _ in mensajes] == ["tope", "uno", "dos"] and completo


# ── Reddit ───────────────────────────────────────────────────────────────────

def _post(pid, fecha=datetime(2019, 3, 1), titulo="Título", texto=""):
    return rd.Post(id=pid, titulo=titulo, selftext=texto, fecha=fecha)


def _comentario(cid, pid, fecha=datetime(2019, 3, 2), texto="hola"):
    return rd.Comentario(id=cid, post_id=pid, texto=texto, fecha=fecha)


FORO_RD = base.Foro(1, "uruguay", "Sin nombre")


def test_reddit_agrupa_por_hilo_con_el_cuerpo_como_un_mensaje_mas(corrida):
    cliente = ClienteRedditFalso(
        posts=[_post("p1", texto="El cuerpo"), _post("p2")],
        comentarios=[_comentario("c1", "p1"), _comentario("c2", "p2"), _comentario("c3", "p1")])
    grupos = rd_adaptador.AdaptadorReddit(cliente, corrida()).recolectar(FORO_RD)
    assert [t for t, _ in grupos["p1"][1]] == ["El cuerpo", "hola", "hola"]
    assert grupos["p2"][0].id == "p2" and len(grupos["p2"][1]) == 1


def test_reddit_no_cuenta_dos_veces_un_comentario_que_repite_el_cursor(corrida):
    """Dos comentarios iguales con distinto id son dos personas; el mismo id no."""
    cliente = ClienteRedditFalso(posts=[_post("p1")], comentarios=[
        _comentario("c1", "p1"), _comentario("c1", "p1"), _comentario("c2", "p1")])
    adaptador = rd_adaptador.AdaptadorReddit(cliente, corrida())
    assert len(adaptador.recolectar(FORO_RD)["p1"][1]) == 2
    assert adaptador.metricas()["comentarios_repetidos"] == 1
    assert adaptador.metricas()["requests"] == 3


def test_reddit_completa_los_posts_viejos_con_comentarios_en_la_ventana(corrida):
    cliente = ClienteRedditFalso(comentarios=[_comentario("c1", "viejo"), _comentario("c2", "perdido")],
                                 por_id=[_post("viejo", fecha=datetime(2018, 1, 1))])
    grupos = rd_adaptador.AdaptadorReddit(cliente, corrida()).recolectar(FORO_RD)
    assert cliente.pedidos_por_id == [["viejo", "perdido"]]
    assert grupos["viejo"][0].id == "viejo"
    # Sin post conserva sus mensajes: el hilo se crea con el id por nombre.
    assert grupos["perdido"][0] is None and len(grupos["perdido"][1]) == 1


def test_reddit_plazo_vencido_abandona_el_foro_sin_guardar_nada(corrida):
    cliente = ClienteRedditFalso(posts=[_post("p1")])
    with pytest.raises(base.PlazoVencido):
        rd_adaptador.AdaptadorReddit(cliente, corrida(ANTES)).recolectar(FORO_RD)


def test_reddit_titulos(corrida):
    adaptador = rd_adaptador.AdaptadorReddit(ClienteRedditFalso(), corrida())
    assert adaptador._titulo(None, "p1") == "p1"
    assert adaptador._titulo(_post("p1", titulo=""), "p1") == "p1"
    assert len(adaptador._titulo(_post("p1", titulo="x" * 300), "p1")) == rd_adaptador.TITULO_MAX
    metricas = adaptador.metricas()
    assert metricas["hilos_sin_post"] == 1 and metricas["titulos_truncados"] == 1


def test_reddit_la_revision_sale_de_lo_bajado():
    assert rd_adaptador.AdaptadorReddit._revision([]) == "0:"
    mensajes = [("a", datetime(2019, 1, 2)), ("b", datetime(2019, 1, 5)), ("c", datetime(2019, 1, 3))]
    assert rd_adaptador.AdaptadorReddit._revision(mensajes) == "3:2019-01-05T00:00:00"


def test_reddit_resolver(corrida):
    assert rd_adaptador.AdaptadorReddit(ClienteRedditFalso(), corrida()).resolver(FORO_RD).nombre == "r/uruguay"
    assert rd_adaptador.AdaptadorReddit(ClienteRedditFalso(nombre=None), corrida()).resolver(FORO_RD) is None


def test_reddit_elige_dump_para_un_anio_cerrado_y_api_para_el_actual():
    assert isinstance(rd_adaptador.elegir_cliente(datetime.now().year, LOG), cliente_api.ClienteApi)
    assert isinstance(rd_adaptador.elegir_cliente(2019, LOG), cliente_dump.ClienteDump)


# Arctic Shift

class _Cuerpo(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


@pytest.fixture
def arctic(monkeypatch):
    """`urlopen` simulado. `responder(ruta, params)` devuelve la lista `data` o lanza."""
    pedidos = []

    def armar(responder):
        def urlopen(pedido, timeout=None):
            url = urllib.parse.urlparse(pedido.full_url)
            params = dict(urllib.parse.parse_qsl(url.query))
            pedidos.append((url.path.removeprefix("/api"), params))
            resultado = responder(url.path.removeprefix("/api"), params)
            if isinstance(resultado, Exception):
                raise resultado
            if isinstance(resultado, bytes):
                return _Cuerpo(resultado)
            return _Cuerpo(json.dumps({"data": resultado}).encode())
        monkeypatch.setattr(urllib.request, "urlopen", urlopen)
        return cliente_api.ClienteApi(LOG, pausa=0), pedidos
    return armar


def _error_http(codigo):
    return urllib.error.HTTPError("http://x", codigo, "error", {}, None)


def _crudo(i, base_utc=1551400000):
    return {"id": f"c{i}", "created_utc": base_utc + i, "link_id": "t3_p1", "body": f"m{i}"}


def test_arctic_lee_la_ventana_como_utc():
    """Con `timestamp()` sobre un naive, en Uruguay se pedía corrida tres horas."""
    assert cliente_api._epoch(datetime(2019, 1, 1, 3)) == 1546311600


def test_arctic_pagina_con_cursor_hasta_una_pagina_corta(arctic):
    def responder(ruta, params):
        return [_crudo(i) for i in range(100)] if len(pedidos) == 1 else [_crudo(200)]
    cliente, pedidos = arctic(responder)
    assert len(list(cliente.comentarios("uruguay", VENTANA))) == 101
    assert pedidos[0][1]["after"] == str(cliente_api._epoch(VENTANA[0]))
    # La segunda página arranca en el segundo siguiente al último de la primera.
    assert pedidos[1][1]["after"] == str(1551400000 + 99 + 1)
    assert cliente.metricas() == {"requests": 2}


def test_arctic_el_limite_de_uso_interrumpe_sin_reintentar(arctic):
    cliente, pedidos = arctic(lambda r, p: _error_http(429))
    with pytest.raises(base.CuotaAgotada):
        list(cliente.posts("uruguay", VENTANA))
    assert len(pedidos) == 1


def test_arctic_reintenta_los_transitorios_y_se_rinde(arctic):
    respuestas = [_error_http(503), TimeoutError("lento"), []]
    cliente, pedidos = arctic(lambda r, p: respuestas.pop(0))
    assert list(cliente.posts("uruguay", VENTANA)) == []
    assert len(pedidos) == 3

    cliente, _ = arctic(lambda r, p: b"no es json")
    with pytest.raises(cliente_api.ErrorDeFuente, match="JSONDecodeError"):
        list(cliente.posts("uruguay", VENTANA))

    cliente, _ = arctic(lambda r, p: _error_http(503))
    with pytest.raises(cliente_api.ErrorDeFuente, match="503"):
        list(cliente.posts("uruguay", VENTANA))

    cliente, _ = arctic(lambda r, p: _error_http(400))
    with pytest.raises(cliente_api.ErrorDeFuente, match="400"):
        list(cliente.posts("uruguay", VENTANA))


def test_arctic_subreddit(arctic):
    cliente, _ = arctic(lambda r, p: [{"display_name": "Uruguay"}])
    assert cliente.subreddit("uruguay") == "r/Uruguay"
    cliente, _ = arctic(lambda r, p: [])
    assert cliente.subreddit("noexiste") is None
    cliente, _ = arctic(lambda r, p: _error_http(400))
    assert cliente.subreddit("uruguay") is None


def test_arctic_posts_por_id_de_a_cien(arctic):
    cliente, pedidos = arctic(lambda r, p: [{"id": i, "title": "T", "created_utc": 1551400000}
                                            for i in p["ids"].split(",")])
    ids = [f"p{i}" for i in range(150)]
    assert [p.id for p in cliente.posts_por_id(ids)] == ids
    assert len(pedidos) == 2 and pedidos[0][0] == "/posts/ids"


# Dumps

@pytest.fixture
def dump(tmp_path):
    def armar(posts=None, comentarios=None, api=None):
        carpeta = tmp_path / "2019"
        carpeta.mkdir(exist_ok=True)
        if posts is not None:
            (carpeta / "r_uruguay_posts.jsonl").write_text("\n".join(posts) + "\n", encoding="utf-8")
        if comentarios is not None:
            (carpeta / "r_uruguay_comments.jsonl").write_text("\n".join(comentarios) + "\n", encoding="utf-8")
        return cliente_dump.ClienteDump(2019, LOG, api=api, raiz=tmp_path)
    return armar


def test_dump_recorta_el_margen_y_sigue_con_una_linea_rota(dump):
    adentro = json.dumps({"id": "c1", "created_utc": 1551400000, "link_id": "t3_p1", "body": "hola"})
    margen = json.dumps({"id": "c2", "created_utc": 1546300800 - 3600, "link_id": "t3_p1", "body": "antes"})
    cliente = dump(comentarios=[adentro, "{roto", "", margen], posts=[
        json.dumps({"id": "p1", "created_utc": 1551400000, "title": "T"})])
    assert [c.id for c in cliente.comentarios("uruguay", VENTANA)] == ["c1"]
    assert [p.id for p in cliente.posts("uruguay", VENTANA)] == ["p1"]
    assert cliente.metricas()["lineas_leidas"] == 4  # las tres de comentarios y el post


def test_dump_subreddit_exige_los_dos_archivos(dump):
    assert dump(comentarios=[]).subreddit("uruguay") is None
    assert dump(comentarios=[], posts=[]).subreddit("uruguay") == "r/uruguay"


def test_dump_el_relleno_de_posts_sale_por_la_api_y_no_rompe_si_falla(dump):
    class Api:
        def posts_por_id(self, ids):
            return [_post(i) for i in ids]

    class ApiRota:
        def posts_por_id(self, ids):
            raise ValueError("sin red")

    assert dump(api=None).posts_por_id(["p1"]) == []
    assert [p.id for p in dump(api=Api()).posts_por_id(["p1"])] == ["p1"]
    assert dump(api=ApiRota()).posts_por_id(["p1"]) == []


# ── Montevideo Portal ────────────────────────────────────────────────────────

def _com(ident, fecha="15/03/2019 21:05:07", txt="hola"):
    return {"id": ident, "date": fecha, "txt": txt}


@pytest.fixture
def portal(corrida):
    def armar(plazo=None, **cliente):
        return mvd_adaptador.AdaptadorMvdPortal(ClienteMvdFalso(**cliente), corrida(plazo))
    return armar


HILO_MVD = base.Hilo("700000", "uc700000")


def test_mvd_nombres_de_seccion():
    assert mvd_adaptador.nombre_de_seccion("Tiempo-libre") == "Tiempo libre"
    assert mvd_adaptador.nombre_de_seccion("Una-Seccion-Nueva") == "Una Seccion Nueva"


def test_mvd_cosecha_deduplica_por_id_y_nunca_por_texto(portal):
    adaptador = portal()
    mensajes = adaptador._cosechar([
        {"coms": [_com(1), _com(2), _com(3, fecha="rota"), _com(4, txt="   ")]},
        # La lista se movió: el 2 vuelve a salir en la página siguiente.
        {"coms": [_com(2), {"date": "15/03/2019 21:05:07", "txt": "sin id"}, {"date": "15/03/2019 21:05:07", "txt": "sin id"}]},
    ])
    # El 1 y el 2 dicen lo mismo, y los dos entran: son dos personas.
    assert [t for t, _ in mensajes] == ["hola", "hola", "sin id", "sin id"]
    metricas = adaptador.metricas()
    assert metricas["mensajes_repetidos"] == 1
    assert metricas["mensajes_sin_fecha"] == 1 and metricas["mensajes_vacios"] == 1


def test_mvd_revision():
    revision = mvd_adaptador.AdaptadorMvdPortal._revision
    assert revision({"cantComs": 3, "coms": [{"id": 5}, {"id": 9}, {"id": "x"}]}) == "3:9"
    assert revision({"cantComs": 0, "coms": []}) == "0:"


def test_mvd_articulo_viejo_no_pide_las_demas_paginas(portal):
    adaptador = portal(resto={700000: [{"coms": [_com(2)]}]})
    adaptador._cache["700000"] = {"coms": [_com(1, fecha="15/03/2018 21:05:07")], "cantPag": 5}
    assert adaptador.mensajes(HILO_MVD, VENTANA) == ([], True)
    assert adaptador.metricas()["hilos_sin_abrir"] == 1


def test_mvd_junta_todas_las_paginas(portal):
    adaptador = portal(resto={700000: [{"coms": [_com(2)]}, {"coms": [_com(3)]}]})
    adaptador._cache["700000"] = {"coms": [_com(1)], "cantPag": 3}
    mensajes, completo = adaptador.mensajes(HILO_MVD, VENTANA)
    assert len(mensajes) == 3 and completo


def test_mvd_pagina_que_falta_deja_el_articulo_incompleto(portal):
    adaptador = portal(resto={700000: [None, {"coms": [_com(3)]}]})
    adaptador._cache["700000"] = {"coms": [_com(1)], "cantPag": 3}
    mensajes, completo = adaptador.mensajes(HILO_MVD, VENTANA)
    assert len(mensajes) == 2 and completo is False
    assert adaptador.metricas()["paginas_faltantes"] == 1


def test_mvd_sin_la_sonda_en_cache_pide_la_pagina(portal):
    adaptador = portal(paginas={700000: {"coms": [_com(1)]}})
    assert len(adaptador.mensajes(HILO_MVD, VENTANA)[0]) == 1
    # Sin comentarios: nada que traer. Si la fuente falla: se rehace entero.
    assert portal(paginas={700000: None}).mensajes(HILO_MVD, VENTANA) == ([], True)
    assert portal(paginas={700000: mvd.ErrorDeFuente("x")}).mensajes(HILO_MVD, VENTANA) == ([], False)


def _fecha_por_id(uc):
    """Un cuarto de los ids no tiene fecha; el año 2019 va del 700.000 al 700.100."""
    if uc % 4 == 0:
        return None
    if uc < 700_000:
        return "2018-06-01"
    return "2019-06-01" if uc < 700_100 else "2020-06-01"


def test_mvd_bisecta_el_anio_con_margen_para_cada_lado(portal):
    adaptador = portal(fecha=_fecha_por_id)
    desde, hasta = adaptador._rango()
    assert desde < 700_000 and 700_100 < hasta
    assert hasta - desde < 200  # no camina medio millón de ids
    # Se bisecta una sola vez por corrida.
    adaptador._cli._fecha = lambda uc: pytest.fail("volvió a bisecar")
    assert adaptador._rango() == (desde, hasta)


def test_mvd_plazo_vencido_bisecando(portal):
    with pytest.raises(base.PlazoVencido):
        portal(plazo=ANTES, fecha=_fecha_por_id)._rango()


def test_mvd_sin_fechas_en_un_tramo_la_biseccion_sigue(portal):
    adaptador = portal(fecha=lambda uc: None)
    assert adaptador._fechado_desde(700_000) is None
    assert adaptador._bisecar("2019-01-01", 700_000, 700_100) == 700_001


def _con_rango(adaptador, desde=700_000, hasta=700_003, **conocidos):
    adaptador._rango_anio = (desde, hasta)
    adaptador._foros["Noticias"] = 7
    return adaptador


def test_mvd_articulos_nuevos_conocidos_y_sin_comentarios(portal):
    adaptador = _con_rango(portal(
        paginas={700_000: {"coms": [_com(1)], "cantComs": 1}, 700_001: None, 700_002: {"coms": [_com(2)], "cantComs": 1}},
        fichas={700_000: ("Noticias", "Un titulo")}))
    adaptador._conocidos["700002"] = (7, 55, None, "1:1")
    articulos = list(adaptador.articulos())
    assert [(h.external_id, h.nombre, id_f, id_t) for h, id_f, id_t, _, _ in articulos] == [
        ("700000", "Un titulo", 7, None),   # nuevo: sale de la ficha
        ("700002", "uc700002", 7, 55),      # conocido: no paga la ficha
    ]
    assert adaptador.todo_ubicado()
    # La sonda queda en caché: `mensajes()` no pide de nuevo.
    assert "700000" in adaptador._cache


def test_mvd_articulo_sin_seccion_no_da_el_anio_por_cubierto(portal):
    adaptador = _con_rango(portal(paginas={700_000: {"coms": [_com(1)]}}))
    assert list(adaptador.articulos()) == []
    assert not adaptador.todo_ubicado()


def test_mvd_articulo_sin_titulo_usa_el_id(portal):
    adaptador = _con_rango(portal(paginas={700_000: {"coms": [_com(1)]}}, fichas={700_000: ("Noticias", None)}))
    assert [a[0].nombre for a in adaptador.articulos()] == ["uc700000"]
    assert adaptador.metricas()["hilos_sin_titulo"] == 1


def test_mvd_sonda_que_falla_corta_en_vez_de_dar_los_ids_por_vacios(portal):
    adaptador = _con_rango(portal(paginas={700_000: {"_error": "HTTP 503"}}))
    assert list(adaptador.articulos()) == []
    assert isinstance(adaptador._corrida.corte, base.RecolectorInterrumpido)


def test_mvd_plazo_vencido_entre_lotes(portal):
    adaptador = _con_rango(portal(plazo=ANTES))
    assert list(adaptador.articulos()) == []
    assert isinstance(adaptador._corrida.corte, base.PlazoVencido)


def test_mvd_foros_vacios_avisan_lo_que_no_recibio_nada(portal):
    adaptador = portal()
    adaptador._foros.update({"Noticias": 1, "Mal-Escrita": 2})
    adaptador._con_hilos.add(1)
    assert adaptador.foros_vacios() == [("Mal-Escrita", 2)]
    assert adaptador.sus_foros() == [("Mal-Escrita", 2), ("Noticias", 1)]


# El cliente del portal, con la sesión simulada

class _RespuestaMvd:
    def __init__(self, status=200, datos=None, headers=None, pedazos=(), sin_json=False):
        self.status_code = status
        self.headers = headers or {}
        self._datos, self._pedazos, self._sin_json = datos, pedazos, sin_json

    def json(self):
        if self._sin_json:
            raise ValueError("no es JSON")
        return self._datos

    def iter_content(self, tamano):
        return iter(self._pedazos)

    def close(self):
        pass


@pytest.fixture
def cliente_portal(monkeypatch):
    def armar(responder):
        import requests

        class Sesion:
            def request(self, metodo, url, **kw):
                resultado = responder(metodo, url, kw)
                if isinstance(resultado, Exception):
                    raise resultado
                return resultado
        cliente = mvd.ClienteMvdPortal()
        monkeypatch.setattr(cliente, "_sesion", lambda: Sesion())
        return cliente, requests
    return armar


def test_cliente_portal_pagina(cliente_portal):
    cliente, _ = cliente_portal(lambda m, u, k: _RespuestaMvd(datos={"coms": [], "pag": k["data"]["pag"]}))
    assert cliente.pagina(700_000, 2)["pag"] == 2
    # `null` contesta un id que no existe o sin comentarios: para el corpus es lo mismo.
    cliente, _ = cliente_portal(lambda m, u, k: _RespuestaMvd(datos=None))
    assert cliente.pagina(700_000) is None
    cliente, _ = cliente_portal(lambda m, u, k: _RespuestaMvd(status=404))
    with pytest.raises(mvd.ErrorDeFuente, match="404"):
        cliente.pagina(700_000)
    cliente, _ = cliente_portal(lambda m, u, k: _RespuestaMvd(sin_json=True))
    with pytest.raises(mvd.ErrorDeFuente):
        cliente.pagina(700_000)


def test_cliente_portal_reintenta_y_cuenta(cliente_portal):
    import requests
    respuestas = [_RespuestaMvd(status=503), requests.ConnectionError(), _RespuestaMvd(datos={"coms": [1]})]
    cliente, _ = cliente_portal(lambda m, u, k: respuestas.pop(0))
    assert cliente.pagina(1) == {"coms": [1]}
    assert cliente.pedidos == 3 and cliente.reintentos == 2

    cliente, _ = cliente_portal(lambda m, u, k: _RespuestaMvd(status=503))
    with pytest.raises(mvd.ErrorDeFuente, match="503"):
        cliente.pagina(1)


def test_cliente_portal_sonda_y_resto_no_tiran_el_lote(cliente_portal):
    def responder(metodo, url, kw):
        return _RespuestaMvd(status=404) if kw["data"]["uc"] == 2 or kw["data"]["pag"] == 3 else _RespuestaMvd(datos={"coms": []})
    cliente, _ = cliente_portal(responder)
    assert [("_error" in p) for p in cliente.sondear([1, 2, 3])] == [False, True, False]
    assert cliente.resto(1, 1) == []
    paginas = cliente.resto(1, 3)
    assert paginas[0] == {"coms": []} and paginas[1] is None
    assert cliente.paginas_extra == 2


@pytest.mark.parametrize("respuesta, ficha", [
    (_RespuestaMvd(status=302, headers={"Location": "https://www.montevideo.com.uy/Noticias/Un-titulo-uc1"}),
     ("Noticias", "Un titulo")),
    (_RespuestaMvd(status=403), (None, None)),
    (_RespuestaMvd(status=200), (None, None)),
])
def test_cliente_portal_ficha(cliente_portal, respuesta, ficha):
    cliente, _ = cliente_portal(lambda m, u, k: respuesta)
    assert cliente.fichas([1]) == {1: ficha}
    assert cliente.bloqueados == (1 if respuesta.status_code == 403 else 0)


def test_cliente_portal_ficha_que_no_responde(cliente_portal):
    cliente, _ = cliente_portal(lambda m, u, k: _RespuestaMvd(status=503))
    assert cliente.ficha(1) == (None, None)


def test_cliente_portal_fecha_del_json_ld_y_su_cache(cliente_portal):
    pedidos = []

    def responder(metodo, url, kw):
        pedidos.append(url)
        return _RespuestaMvd(pedazos=[b'<script>{"datePublished":', b' "2019-03-15T10:00:00"}</script>'])
    cliente, _ = cliente_portal(responder)
    assert cliente.fechas([1, 2]) == ["2019-03-15", "2019-03-15"]
    assert len(pedidos) == 2
    assert cliente.fecha(1) == "2019-03-15"
    assert len(pedidos) == 2  # las bisecciones pisan los mismos ids


@pytest.mark.parametrize("respuesta", [
    _RespuestaMvd(status=403),                                 # Cloudflare
    _RespuestaMvd(status=404),
    _RespuestaMvd(pedazos=[b"sin json-ld"]),                   # galerías y videos
    _RespuestaMvd(pedazos=[b"x" * (mvd.TOPE_LECTURA + 1)]),    # no se lee la página entera
])
def test_cliente_portal_sin_fecha(cliente_portal, respuesta):
    cliente, _ = cliente_portal(lambda m, u, k: respuesta)
    assert cliente.fecha(1) is None
