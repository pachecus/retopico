"""Una corrida entera de cada red contra la base de prueba, con la fuente simulada.

Entra por `ejecutar()`, como el orquestador. Comprueba lo que queda en la base:
los hilos, los mensajes de la ventana, las marcas de avance y que releer no
duplique. Cada test usa un foro nuevo que se borra al terminar, con sus hilos y
mensajes: si quedaran, el snapshot 2019 dejaría de coincidir con su conteo.

Los demás foros de cada red no se tocan: para la fuente simulada no existen, así
que quedan sin resolver y se saltean. YouTube es la excepción: antes de recorrer
los catálogos relee los videos vencidos de **toda** la red, por id y sin pasar
por su foro, y la fuente simulada contestaría por cada video real del 2019. Sus
tests limitan el refresco al foro del test (`refresco_solo_de`). Por las dudas,
`corpus_intacto` corta el test que deje el snapshot 2019 distinto de como lo
encontró.
"""

from datetime import datetime, timedelta

import pytest
import requests

from conftest import ID_SNAPSHOT_2019, nombre_unico
from fuentes_simuladas import (  # noqa: F401
    ANTES, ApiYouTube, ClienteMvdFalso, ClienteRedditFalso, Respuesta, SesionFalsa, sin_esperas,
)
from lib.db_manager import crud
from lib.db_manager.models import Forum, Message, Snapshot, SocialMedia, Thread
from lib.joblog import JobLog
from lib.collectors import base
from lib.collectors.gameover import adaptador as gameover
from lib.collectors.gameover import cliente as go
from lib.collectors.montevideoportal import adaptador as portal
from lib.collectors.reddit import adaptador as reddit
from lib.collectors.reddit.cliente import Comentario, Post
from lib.collectors.uruguaymilitaria import adaptador as militaria
from lib.collectors.uruguaymilitaria import cliente as um
from lib.collectors.youtube import adaptador as youtube
from lib.collectors.youtube import cliente as yt

pytestmark = [pytest.mark.db, pytest.mark.usefixtures("sin_esperas")]

LOG = JobLog("tests", "collectors_redes")
# Adentro de la ventana de la base de prueba (`anio_en_curso`: 2026).
EN_VENTANA = datetime(2026, 6, 15, 12, 0)


def _id_de_red(nombre):
    from lib.db_manager.database import SessionLocal

    with SessionLocal() as sesion:
        return sesion.query(SocialMedia.id_sm).filter(SocialMedia.name_sm == nombre).scalar()


def _borrar_foro(sesion, id_f):
    hilos = sesion.query(Thread.id_t).filter(Thread.id_f == id_f)
    sesion.query(Message).filter(Message.id_t.in_(hilos.scalar_subquery())).delete(synchronize_session=False)
    sesion.query(Thread).filter(Thread.id_f == id_f).delete(synchronize_session=False)
    sesion.query(Forum).filter(Forum.id_f == id_f).delete(synchronize_session=False)


@pytest.fixture
def foro(engine):
    """`foro("Reddit", "sub")`: un foro nuevo de esa red. Se borra al terminar."""
    from lib.db_manager.database import SessionLocal

    creados = []

    def crear(red, external):
        id_sm = _id_de_red(red)
        with SessionLocal() as sesion:
            id_f = crud.crear_foro(sesion, id_sm, external, "Sin nombre todavía").id_f
            sesion.commit()
        creados.append(id_f)
        return id_sm, id_f
    yield crear
    with SessionLocal() as sesion:
        for id_f in creados:
            _borrar_foro(sesion, id_f)
        sesion.commit()


@pytest.fixture(autouse=True)
def corpus_intacto(engine):
    """Que la corrida no haya tocado el snapshot 2019: ni un mensaje de más ni de
    menos por debajo del corte, ni su conteo. Si lo tocó, la base de prueba ya no
    sirve y hay que rearmarla (ver README)."""
    from lib.db_manager.database import SessionLocal

    def estado():
        with SessionLocal() as sesion:
            snap = sesion.get(Snapshot, ID_SNAPSHOT_2019)
            if snap is None:
                return None
            debajo = sesion.query(Message).filter(Message.id_m <= snap.max_id_m_ss).count()
            return debajo, snap.msg_qtty_ss
    antes = estado()
    yield
    assert estado() == antes, "la corrida cambió el snapshot 2019 de la base de prueba"


@pytest.fixture
def refresco_solo_de(monkeypatch):
    """`refresco_solo_de(id_f)`: el refresco de YouTube relee sólo los videos de ese
    foro. Sin esto relee todos los de la red, los del corpus 2019 incluidos, y los
    reconcilia contra la fuente simulada: los borraría."""
    def limitar(id_f):
        def hilos(session, id_sm, antes_de):
            return [(h.id_t, h.external_id_t, h.name_t, h.external_rev_t)
                    for h in crud._hilos_a_refrescar(session, id_sm, antes_de)
                    .filter(Thread.id_f == id_f).order_by(Thread.id_t).all()]
        monkeypatch.setattr(crud, "hilos_a_refrescar", hilos)
    return limitar


def _ejecutar(modulo, id_sm, **kw):
    from lib.db_manager.database import SessionLocal

    with SessionLocal() as sesion:
        modulo.ejecutar(sesion, id_sm, LOG, **kw)


def _mensajes(id_f):
    from lib.db_manager.database import SessionLocal

    with SessionLocal() as sesion:
        filas = (sesion.query(Thread.external_id_t, Message.message_m)
                 .join(Message, Message.id_t == Thread.id_t).filter(Thread.id_f == id_f)
                 .order_by(Message.id_m).all())
    return [tuple(f) for f in filas]


def _foro_guardado(id_f):
    from lib.db_manager.database import SessionLocal

    with SessionLocal() as sesion:
        fila = sesion.get(Forum, id_f)
        return fila.name_f, fila.last_update_f


@pytest.fixture
def sesion_falsa(monkeypatch):
    """Lo que pidan los clientes por `requests.Session` responde esta sesión."""
    def armar(rutas):
        falsa = SesionFalsa(rutas)
        monkeypatch.setattr(requests.Session, "get", lambda self, url, timeout=None, **kw: falsa.get(url))
        return falsa
    return armar


# ── GameOver ─────────────────────────────────────────────────────────────────

def _go_catalogo(n, *filas):
    """El catálogo de una sola página. Pedir la siguiente repite esa misma, como
    hace la vista normal del foro cuando se termina la paginación."""
    pagina = Respuesta('<div id="pagetitle"><span class="forumtitle">Foro simulado</span></div>' + "".join(filas))
    return {go.CATALOGO.format(base=go.BASE, n=n, pp=go.HILOS_POR_PAGINA, p=p): pagina for p in (1, 2)}


def _go_fila(t, respuestas):
    return (f'<li class="threadbit" id="thread_{t}"><a class="title">Hilo {t}</a>'
            '<div class="author"><span class="label">x, 01-03-2026, 10:00 AM</span></div>'
            f'<ul class="threadstats"><li>Respuestas: {respuestas}</li></ul>'
            '<dl class="threadlastpost"><dd>05-03-2026, 11:00 AM</dd></dl></li>')


def _go_hilo(t, *textos):
    posts = "".join(f'<div class="post"><div class="posttop"><div class="date">05-03-2026, 11:00 AM</div></div>'
                    f'<div class="posttext">{x}</div></div>' for x in textos)
    return {f"{go.ARCHIVE}/t-{t}-p-1.html": Respuesta(posts)}


def test_gameover_guarda_y_al_releer_agrega_solo_lo_nuevo(foro, sesion_falsa):
    id_sm, id_f = foro("GameOver Uruguay", "987654")
    sesion_falsa({**_go_catalogo("987654", _go_fila(801, 1)), **_go_hilo(801, "uno", "dos")})
    _ejecutar(gameover, id_sm)
    assert _mensajes(id_f) == [("801", "uno"), ("801", "dos")]
    nombre, marca = _foro_guardado(id_f)
    assert nombre == "Foro simulado" and marca is not None  # quedó cubierto

    # Sin cambios: la revisión es la misma y el hilo ni se abre.
    falsa = sesion_falsa({**_go_catalogo("987654", _go_fila(801, 1)), **_go_hilo(801, "uno", "dos")})
    _ejecutar(gameover, id_sm)
    assert f"{go.ARCHIVE}/t-801-p-1.html" not in falsa.pedidos

    # Una respuesta nueva: se relee entero y entra sólo esa.
    sesion_falsa({**_go_catalogo("987654", _go_fila(801, 2)), **_go_hilo(801, "uno", "dos", "tres")})
    _ejecutar(gameover, id_sm)
    assert [t for _, t in _mensajes(id_f)] == ["uno", "dos", "tres"]


def test_gameover_hilo_incompleto_no_cubre_el_foro_y_se_rehace(foro, sesion_falsa):
    id_sm, id_f = foro("GameOver Uruguay", "987655")
    sesion_falsa(_go_catalogo("987655", _go_fila(802, 1)))  # el hilo contesta 404
    _ejecutar(gameover, id_sm)
    assert _foro_guardado(id_f)[1] is None

    # Misma revisión, pero la pasada anterior no terminó: se vuelve a abrir.
    falsa = sesion_falsa({**_go_catalogo("987655", _go_fila(802, 1)), **_go_hilo(802, "uno")})
    _ejecutar(gameover, id_sm)
    assert f"{go.ARCHIVE}/t-802-p-1.html" in falsa.pedidos
    assert [t for _, t in _mensajes(id_f)] == ["uno"]
    assert _foro_guardado(id_f)[1] is not None


# ── UruguayMilitaria ─────────────────────────────────────────────────────────

def test_militaria_corrida_entera(foro, sesion_falsa):
    id_sm, id_f = foro("UruguayMilitaria", "987656")
    fila = ('<tr><td><span id="tid_803">Hilo 803</span></td><td><i class="fa-comments"></i> 1</td>'
            '<td><span class="smalltext">03-05-2026, 11:00 AM</span></td></tr>')
    post = ('<div class="post"><div class="dateline">03-05-2026, 11:00 AM</div>'
            '<div class="message">Mi opinión</div></div>')
    sesion_falsa({
        um.CATALOGO.format(base=um.BASE, n="987656", p=1): Respuesta(
            f"<title>{um.PREFIJO_TITULO}Simulado</title><table>{fila}</table>"),
        f"{um.ARCHIVE}?thread-803.html": Respuesta(post),
    })
    _ejecutar(militaria, id_sm)
    assert _mensajes(id_f) == [("803", "Mi opinión")]
    assert _foro_guardado(id_f)[0] == "Simulado"


# ── YouTube ──────────────────────────────────────────────────────────────────

def _api_youtube(comentarios, conteo):
    return ApiYouTube(
        channels=lambda kw: ({"items": [{"snippet": {"title": "Canal simulado"},
                                         "contentDetails": {"relatedPlaylists": {"uploads": "UU9"}}}]}
                             if kw.get("forHandle") == "canal-simulado" else {"items": []}),
        playlistItems={"items": [{"snippet": {"publishedAt": "2026-01-10T12:00:00Z", "title": "Un video",
                                              "resourceId": {"videoId": "vid801"}}}]},
        videos={"items": [{"id": "vid801", "statistics": {"commentCount": str(conteo)}}]},
        commentThreads={"items": [{"id": f"h{i}", "snippet": {"totalReplyCount": 0, "topLevelComment": {"snippet": {
            "textDisplay": texto, "publishedAt": "2026-06-15T12:00:00Z"}}}} for i, texto in enumerate(comentarios)]},
    )


def _youtube_simulado(monkeypatch, comentarios, conteo):
    monkeypatch.setenv("YT_API_KEY_1", "clave-de-prueba")
    monkeypatch.delenv("YT_API_KEY_2", raising=False)
    monkeypatch.setattr(yt, "build", lambda *a, **k: _api_youtube(comentarios, conteo))


def test_youtube_corrida_entera(foro, monkeypatch, refresco_solo_de):
    id_sm, id_f = foro("Youtube", "@canal-simulado")
    refresco_solo_de(id_f)
    _youtube_simulado(monkeypatch, ["bárbaro", "tremendo"], 2)

    _ejecutar(youtube, id_sm)
    assert _mensajes(id_f) == [("vid801", "bárbaro"), ("vid801", "tremendo")]
    assert _foro_guardado(id_f)[0] == "Canal simulado"


def test_youtube_refresca_un_video_vencido_y_lo_deja_como_la_fuente(foro, monkeypatch, refresco_solo_de):
    from lib.db_manager.database import SessionLocal

    id_sm, id_f = foro("Youtube", "@canal-simulado")
    refresco_solo_de(id_f)
    _youtube_simulado(monkeypatch, ["bárbaro", "tremendo"], 2)
    _ejecutar(youtube, id_sm)

    # Se leyó hace dos meses y desde entonces borraron un comentario. El conteo es
    # el mismo, así que la caminata no lo abriría: lo encuentra el refresco.
    with SessionLocal() as sesion:
        sesion.query(Thread).filter(Thread.id_f == id_f).update(
            {Thread.last_update_t: datetime.now() - timedelta(days=youtube.DIAS_REFRESCO + 35)})
        sesion.commit()
    _youtube_simulado(monkeypatch, ["bárbaro"], 2)
    _ejecutar(youtube, id_sm)

    assert _mensajes(id_f) == [("vid801", "bárbaro")]
    with SessionLocal() as sesion:
        hilo = sesion.query(Thread).filter(Thread.id_f == id_f).one()
        assert hilo.last_update_t > datetime.now() - timedelta(days=1)   # queda leído de nuevo


def test_youtube_sin_keys_es_un_error_de_configuracion(foro, monkeypatch):
    id_sm, _ = foro("Youtube", "@otro-canal")
    for n in range(1, 10):
        monkeypatch.delenv(f"YT_API_KEY_{n}", raising=False)
    with pytest.raises(RuntimeError, match="YT_API_KEY"):
        _ejecutar(youtube, id_sm)


# ── YouTube: la revisión a mano de un video frenado ──────────────────────────

@pytest.fixture
def video_guardado(foro, monkeypatch, refresco_solo_de):
    """Un video con dos comentarios ya guardados, como lo deja una corrida. Devuelve
    su `id_t`."""
    from lib.db_manager.database import SessionLocal

    id_sm, id_f = foro("Youtube", "@canal-simulado")
    refresco_solo_de(id_f)
    _youtube_simulado(monkeypatch, ["bárbaro", "tremendo"], 2)
    _ejecutar(youtube, id_sm)
    with SessionLocal() as sesion:
        hilo = sesion.query(Thread).filter(Thread.id_f == id_f).one()
        # Como lo deja el freno: con mensajes, pero sin marca de lectura completa.
        hilo.last_update_t = None
        sesion.commit()
        return hilo.id_t, id_f


def _marca(id_t):
    from lib.db_manager.database import SessionLocal

    with SessionLocal() as sesion:
        return sesion.get(Thread, id_t).last_update_t


def _revisar(monkeypatch, id_t, comentarios, respuesta=None):
    """Corre la revisión con YouTube devolviendo esos comentarios y, si pregunta,
    contestando `respuesta`."""
    from lib.collectors.youtube import revisar

    _youtube_simulado(monkeypatch, comentarios, len(comentarios))
    preguntas = []

    def contestar(pregunta):
        preguntas.append(pregunta)
        assert respuesta is not None, "preguntó si aplicar y el test no lo esperaba"
        return respuesta
    monkeypatch.setattr("builtins.input", contestar)
    return revisar.revisar(id_t), preguntas


def test_revisar_un_hilo_que_no_existe(capsys):
    from lib.collectors.youtube import revisar

    assert revisar.revisar(999_999_999) == 1
    assert "No existe el hilo 999999999." in capsys.readouterr().out


def test_revisar_un_hilo_que_no_es_de_youtube(foro, capsys):
    from lib.db_manager.database import SessionLocal
    from lib.collectors.youtube import revisar

    _, id_f = foro("Reddit", nombre_unico("sub"))
    with SessionLocal() as sesion:
        id_t = crud.crear_hilo(sesion, id_f, "post1", "Un post")
        sesion.commit()
    assert revisar.revisar(id_t) == 1
    assert f"El hilo {id_t} es de Reddit, no de YouTube." in capsys.readouterr().out


def test_revisar_sin_cambios_marca_el_hilo_sin_preguntar(video_guardado, monkeypatch, capsys):
    id_t, id_f = video_guardado
    codigo, preguntas = _revisar(monkeypatch, id_t, ["bárbaro", "tremendo"])
    assert (codigo, preguntas) == (0, [])
    assert "No hay nada que cambiar. El hilo quedó marcado como leído." in capsys.readouterr().out
    assert _marca(id_t) is not None
    assert _mensajes(id_f) == [("vid801", "bárbaro"), ("vid801", "tremendo")]


def test_revisar_muestra_lo_que_cambiaria_y_al_cancelar_no_toca_nada(video_guardado, monkeypatch, capsys):
    id_t, id_f = video_guardado
    codigo, preguntas = _revisar(monkeypatch, id_t, ["bárbaro", "nuevo"], respuesta="n")
    salida = capsys.readouterr().out
    assert (codigo, len(preguntas)) == (0, 1)
    for linea in ("YouTube devolvió:  2 (completo)", "Guardados antes:   2", "Se insertarían:    1",
                  "Se borrarían:      1", "   - tremendo", "Cancelado. No se cambió nada"):
        assert linea in salida
    # La reconciliación se hizo en la transacción y se deshizo: el hilo sigue pendiente.
    assert _mensajes(id_f) == [("vid801", "bárbaro"), ("vid801", "tremendo")]
    assert _marca(id_t) is None


def test_revisar_confirmado_aplica_sin_freno(video_guardado, monkeypatch, capsys):
    id_t, id_f = video_guardado
    # Borrar todo lo guardado activaría el freno en una corrida; acá se fuerza.
    codigo, _ = _revisar(monkeypatch, id_t, [], respuesta="s")
    assert codigo == 0
    assert "Aplicado. El hilo quedó marcado como leído." in capsys.readouterr().out
    assert _mensajes(id_f) == []
    assert _marca(id_t) is not None


def test_revisar_muestra_solo_algunos_de_los_que_borraria(video_guardado, monkeypatch, capsys):
    id_t, id_f = video_guardado
    _revisar(monkeypatch, id_t, [f"comentario {i}" for i in range(8)], respuesta="s")
    _revisar(monkeypatch, id_t, [], respuesta="n")
    salida = capsys.readouterr().out
    assert "Se borrarían:      8" in salida and "   ... y 3 más" in salida
    assert len(_mensajes(id_f)) == 8                     # se canceló


@pytest.mark.parametrize("error, aviso", [
    ("quotaExceeded", "Sin cuota:"),
    ("backendError", "La lectura no terminó bien. No se cambió nada"),
])
def test_revisar_sin_una_lectura_completa_no_cambia_nada(video_guardado, monkeypatch, capsys, error, aviso):
    import json

    import httplib2
    from googleapiclient.errors import HttpError

    from lib.collectors.youtube import revisar

    id_t, id_f = video_guardado
    falla = HttpError(httplib2.Response({"status": 403 if error == "quotaExceeded" else 500}),
                      json.dumps({"error": {"errors": [{"reason": error}]}}).encode())
    monkeypatch.setattr(yt, "build", lambda *a, **k: ApiYouTube(commentThreads=falla))
    monkeypatch.setattr("builtins.input", lambda _: pytest.fail("no tenía que preguntar"))
    assert revisar.revisar(id_t) == 1
    assert aviso in capsys.readouterr().out
    assert _mensajes(id_f) == [("vid801", "bárbaro"), ("vid801", "tremendo")]
    assert _marca(id_t) is None


# ── Reddit ───────────────────────────────────────────────────────────────────

class RedditSimulado(ClienteRedditFalso):
    """Sólo existe el subreddit de prueba: los demás foros quedan sin resolver."""

    def __init__(self, sub, **kw):
        super().__init__(nombre=f"r/{sub}", **kw)
        self.sub = sub

    def subreddit(self, nombre):
        return self._nombre if nombre == self.sub else None


def _post(pid, titulo="Un post", texto="", fecha=EN_VENTANA):
    return Post(id=pid, titulo=titulo, selftext=texto, fecha=fecha)


def _comentario(cid, pid, texto="hola", fecha=EN_VENTANA):
    return Comentario(id=cid, post_id=pid, texto=texto, fecha=fecha)


def test_reddit_corrida_entera(foro):
    sub = nombre_unico("sub")
    id_sm, id_f = foro("Reddit", sub)
    cliente = RedditSimulado(
        sub,
        posts=[_post("p801", titulo="x" * 300, texto="El cuerpo del post")],
        comentarios=[_comentario("c1", "p801", "uno"), _comentario("c1", "p801", "uno"),
                     _comentario("c2", "viejo", "dos"), _comentario("c3", "perdido", "tres")],
        por_id=[_post("viejo", titulo="De antes", fecha=datetime(2025, 3, 1))])
    _ejecutar(reddit, id_sm, armar_cliente=lambda c: cliente)

    assert sorted(_mensajes(id_f)) == [("p801", "El cuerpo del post"), ("p801", "uno"),
                                       ("perdido", "tres"), ("viejo", "dos")]
    nombre, marca = _foro_guardado(id_f)
    assert nombre == f"r/{sub}" and marca is not None

    from lib.db_manager.database import SessionLocal
    with SessionLocal() as sesion:
        titulos = dict(sesion.query(Thread.external_id_t, Thread.name_t).filter(Thread.id_f == id_f).all())
    assert len(titulos["p801"]) == reddit.TITULO_MAX  # con 300 reventaría contra la columna
    assert titulos["viejo"] == "De antes"
    assert titulos["perdido"] == "perdido"           # sin post conserva sus mensajes

    # Releer lo mismo no agrega nada; un comentario nuevo entra solo.
    _ejecutar(reddit, id_sm, armar_cliente=lambda c: cliente)
    assert len(_mensajes(id_f)) == 4
    cliente._comentarios = [*cliente._comentarios, _comentario("c4", "p801", "cuatro", EN_VENTANA + timedelta(hours=1))]
    _ejecutar(reddit, id_sm, armar_cliente=lambda c: cliente)
    assert ("p801", "cuatro") in _mensajes(id_f) and len(_mensajes(id_f)) == 5


def test_reddit_plazo_vencido_al_guardar_no_cubre_el_foro(foro):
    from lib.db_manager.database import SessionLocal

    sub = nombre_unico("sub")
    _, id_f = foro("Reddit", sub)
    with SessionLocal() as sesion:
        corrida = base.abrir(sesion, LOG, plazo=ANTES)
        adaptador = reddit.AdaptadorReddit(RedditSimulado(sub), corrida)
        grupos = {"p1": (_post("p1"), [("hola", EN_VENTANA)])}
        with pytest.raises(base.PlazoVencido):
            adaptador.guardar_foro(base.Foro(id_f, sub, "x"), grupos)
    assert _foro_guardado(id_f)[1] is None
    assert _mensajes(id_f) == []


# ── Montevideo Portal ────────────────────────────────────────────────────────

# Ids muy por encima de los del corpus de 2019, para no pisar sus artículos.
ARTICULO = 1_150_003
SECCION = "Seccion-De-Prueba"


def _fecha_portal(uc):
    if uc < 1_150_000:
        return "2025-06-01"
    return "2026-06-01" if uc < 1_150_010 else "2027-06-01"


def _com(ident, texto):
    return {"id": ident, "date": "15/06/2026 09:00:00", "txt": texto}


@pytest.fixture
def seccion_limpia(engine):
    """El portal crea la sección solo, y al cerrar marca todos los foros de la red:
    al terminar se borra la creada y se dejan las marcas como estaban."""
    from lib.db_manager.database import SessionLocal

    id_sm = _id_de_red("Montevideo Portal")
    with SessionLocal() as sesion:
        antes = dict(sesion.query(Forum.id_f, Forum.last_update_f).filter(Forum.id_sm == id_sm).all())
    yield id_sm
    with SessionLocal() as sesion:
        for id_f, in sesion.query(Forum.id_f).filter(Forum.id_sm == id_sm).all():
            if id_f in antes:
                sesion.query(Forum).filter(Forum.id_f == id_f).update(
                    {Forum.last_update_f: antes[id_f]}, synchronize_session=False)
            else:
                _borrar_foro(sesion, id_f)
        sesion.commit()


def _foro_de_seccion():
    from lib.db_manager.database import SessionLocal

    with SessionLocal() as sesion:
        return sesion.query(Forum.id_f).filter(Forum.external_id_f == SECCION).scalar()


def _portal_simulado(monkeypatch, *comentarios, cant_coms=None, **kw):
    cliente = ClienteMvdFalso(
        paginas={ARTICULO: {"coms": list(comentarios), "cantComs": cant_coms or len(comentarios)}},
        fichas={ARTICULO: (SECCION, "Un articulo")}, fecha=_fecha_portal, **kw)
    monkeypatch.setattr(portal, "ClienteMvdPortal", lambda: cliente)
    return cliente


def test_portal_crea_la_seccion_y_guarda_el_articulo(seccion_limpia, monkeypatch):
    id_sm = seccion_limpia
    _portal_simulado(monkeypatch, _com(1, "uno"), _com(2, "dos"))
    _ejecutar(portal, id_sm)

    id_f = _foro_de_seccion()
    assert sorted(_mensajes(id_f)) == [(str(ARTICULO), "dos"), (str(ARTICULO), "uno")]
    nombre, marca = _foro_guardado(id_f)
    assert nombre == "Seccion De Prueba" and marca is not None

    # Sin cambios: se saltea por revisión, sin pedir la ficha de nuevo.
    cliente = _portal_simulado(monkeypatch, _com(1, "uno"), _com(2, "dos"))
    cliente.fichas = lambda ucs: pytest.fail("pidió la ficha de un artículo conocido")
    _ejecutar(portal, id_sm)
    assert len(_mensajes(id_f)) == 2

    # Un comentario nuevo mueve la revisión: se relee y entra sólo ese.
    cliente = _portal_simulado(monkeypatch, _com(1, "uno"), _com(2, "dos"), _com(3, "tres"))
    cliente.fichas = lambda ucs: pytest.fail("pidió la ficha de un artículo conocido")
    _ejecutar(portal, id_sm)
    assert len(_mensajes(id_f)) == 3


def test_portal_sonda_que_falla_interrumpe_y_no_cubre_nada(seccion_limpia, monkeypatch):
    cliente = _portal_simulado(monkeypatch, _com(1, "uno"))
    cliente._paginas[ARTICULO - 1] = {"_error": "HTTP 503"}
    with pytest.raises(base.RecolectorInterrumpido):
        _ejecutar(portal, seccion_limpia)


# ── El esqueleto: `correr` y `recorrer` ──────────────────────────────────────

class AdaptadorFalso:
    """Un adaptador mínimo, para mirar lo que hace el esqueleto."""

    def __init__(self, corrida, external, hilos, mensajes):
        self._corrida, self._external, self._hilos, self._mensajes = corrida, external, hilos, mensajes

    def metricas(self):
        return {"foros": 99, "propia": 1}  # `foros` choca con las estadísticas

    def resolver(self, foro):
        return foro._replace(nombre="Resuelto") if foro.external_id == self._external else None

    def hilos(self, foro):
        return iter(self._hilos)

    def mensajes(self, hilo, ventana):
        return self._mensajes(self._corrida, hilo)


def _correr_falso(id_sm, external, hilos, mensajes, plazo=None, caminar=base.recorrer):
    from lib.db_manager.database import SessionLocal

    with SessionLocal() as sesion:
        base.correr(sesion, id_sm, LOG, plazo,
                    lambda corrida: AdaptadorFalso(corrida, external, hilos, mensajes), caminar=caminar)


HILO = base.Hilo("h1", "Un hilo", None, "rev1")


@pytest.fixture
def resumenes(monkeypatch):
    """Los resúmenes de corrida que se escribieron."""
    vistos = []
    original = LOG.info

    def espiar(evento, **datos):
        if evento == "resumen":
            vistos.append(datos)
        original(evento, **datos)
    monkeypatch.setattr(LOG, "info", espiar)
    return vistos


def test_recorrer_no_repite_un_hilo_que_el_catalogo_trae_dos_veces(foro):
    externo = nombre_unico("ext")
    id_sm, id_f = foro("Reddit", externo)
    _correr_falso(id_sm, externo, [HILO, HILO], lambda c, h: ([("hola", EN_VENTANA)], True))
    assert _mensajes(id_f) == [("h1", "hola")]
    assert _foro_guardado(id_f)[0] == "Resuelto"


def test_el_corte_a_mitad_guarda_lo_del_hilo_y_no_cubre_el_foro(foro, resumenes):
    externo = nombre_unico("ext")
    id_sm, id_f = foro("Reddit", externo)

    def corta(corrida, hilo):
        corrida.pedir_corte(base.CuotaAgotada("sin cuota"))
        return [("alcanzó a bajar", EN_VENTANA)], False

    with pytest.raises(base.CuotaAgotada):
        _correr_falso(id_sm, externo, [HILO, HILO._replace(external_id="h2")], corta)
    # Lo bajado quedó guardado, pero el foro no se dio por cubierto.
    assert _mensajes(id_f) == [("h1", "alcanzó a bajar")]
    assert _foro_guardado(id_f)[1] is None
    assert resumenes[-1]["cerrado"] == "interrumpido"


def test_un_plazo_vencido_no_arranca_ningun_foro(foro):
    externo = nombre_unico("ext")
    id_sm, id_f = foro("Reddit", externo)
    with pytest.raises(base.PlazoVencido):
        _correr_falso(id_sm, externo, [HILO], lambda c, h: ([], True), plazo=ANTES)
    assert _mensajes(id_f) == []


def test_correr_deja_pasar_el_error_con_el_resumen_escrito(foro, resumenes):
    externo = nombre_unico("ext")
    id_sm, _ = foro("Reddit", externo)

    def explota(corrida, id_sm, adaptador):
        raise ValueError("se rompió")

    with pytest.raises(ValueError, match="se rompió"):
        _correr_falso(id_sm, externo, [], None, caminar=explota)
    # La métrica que choca con las estadísticas se renombra: no pierde el resumen.
    assert resumenes[-1]["cerrado"] == "error"
    assert resumenes[-1]["fuente_foros"] == 99 and resumenes[-1]["propia"] == 1


def test_foro_sin_identificador_se_saltea(foro):
    from lib.db_manager.database import SessionLocal

    externo = nombre_unico("ext")
    id_sm, id_f = foro("Reddit", externo)
    with SessionLocal() as sesion:
        fila = sesion.get(Forum, id_f)
        fila.external_id_f = None
        sesion.commit()
    _correr_falso(id_sm, externo, [HILO], lambda c, h: pytest.fail("abrió un foro sin identificador"))
    assert _foro_guardado(id_f)[1] is None
