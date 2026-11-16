"""Cómo recorren la fuente los tres foros que se leen por HTTP: GameOver,
UruguayMilitaria y ForoBolso, con la sesión simulada.

Lo que se prueba es lo que perdería mensajes sin avisar: la paginación, la ventana,
los reintentos, qué pasa si se corta a mitad, y que un hilo que no se pudo leer
entero quede incompleto para rehacerlo. El tratamiento del texto no: el recolector
guarda lo que trae, y lo que no se use se saca en el preprocesamiento.
"""

from datetime import datetime, timezone

import pytest

from fuentes_simuladas import ANTES, VENTANA, Respuesta, SesionFalsa, corrida, sin_esperas  # noqa: F401
from lib.joblog import JobLog
from lib.collectors import base
from lib.collectors.forobolso import adaptador as fb_adaptador
from lib.collectors.forobolso import cliente as fb
from lib.collectors.gameover import adaptador as go_adaptador
from lib.collectors.gameover import cliente as go
from lib.collectors.uruguaymilitaria import adaptador as um_adaptador
from lib.collectors.uruguaymilitaria import cliente as um

pytestmark = pytest.mark.usefixtures("sin_esperas")

LOG = JobLog("tests", "collectors_foros")


# ── GameOver ─────────────────────────────────────────────────────────────────

def go_catalogo(n, pagina):
    return go.CATALOGO.format(base=go.BASE, n=n, pp=go.HILOS_POR_PAGINA, p=pagina)


def go_hilo(t, pagina):
    return f"{go.ARCHIVE}/t-{t}-p-{pagina}.html"


def go_fila(t, creado="01-03-2019, 10:00 AM", ultimo="05-03-2019, 11:00 AM", respuestas=12):
    return (f'<li class="threadbit" id="thread_{t}"><a class="title">Hilo {t}</a>'
            f'<div class="author"><span class="label">Iniciado por x, {creado}</span></div>'
            f'<ul class="threadstats"><li>Respuestas: {respuestas}</li></ul>'
            f'<dl class="threadlastpost"><dd>x</dd><dd>{ultimo}</dd></dl></li>')


def go_pagina_catalogo(*filas, titulo="Consolas"):
    return Respuesta(f'<div id="pagetitle"><span class="forumtitle">{titulo}</span></div>' + "".join(filas))


def go_post(fecha, texto="hola"):
    return (f'<div class="post"><div class="posttop"><div class="date">{fecha}</div></div>'
            f'<div class="posttext">{texto}</div></div>')


def go_pagina_hilo(t, *posts, ultima=1):
    paginas = "".join(f'<a href="t-{t}-p-{p}.html">{p}</a>' for p in range(2, ultima + 1))
    return Respuesta(f'<div id="pagenumbers">{paginas}</div>' + "".join(posts))


@pytest.fixture
def gameover(corrida):
    def armar(rutas=None, plazo=None):
        cliente = go.ClienteGameOver(LOG, pausa=0)
        cliente._ses = SesionFalsa(rutas)
        return go_adaptador.AdaptadorGameOver(cliente, corrida(plazo)), cliente._ses
    return armar


FORO = base.Foro(1, "76", "Sin nombre")
HILO = base.Hilo("55", "Hilo 55")


def test_gameover_resuelve_el_foro_sin_pedir_dos_veces_la_primera_pagina(gameover):
    adaptador, sesion = gameover({go_catalogo("76", 1): go_pagina_catalogo(go_fila(55))})
    assert adaptador.resolver(FORO).nombre == "Consolas"
    assert [h.external_id for h in adaptador.hilos(FORO)] == ["55"]
    # La página 1 se reusa; la 2 no aportó nada y cortó el catálogo.
    assert sesion.pedidos.count(go_catalogo("76", 1)) == 1


@pytest.mark.parametrize("external, rutas", [
    ("abc", {}),                                                         # id mal escrito
    ("76", {go_catalogo("76", 1): Respuesta("<html>la portada</html>")}),  # id inválido: 200 con la portada
    ("76", {go_catalogo("76", 1): Respuesta(status=403)}),                 # la fuente falla
])
def test_gameover_foro_que_no_se_puede_resolver(gameover, external, rutas):
    adaptador, _ = gameover(rutas)
    assert adaptador.resolver(FORO._replace(external_id=external)) is None


def test_gameover_catalogo_con_revision_y_que_corta_cuando_se_repite(gameover):
    adaptador, _ = gameover({
        go_catalogo("76", 1): go_pagina_catalogo(go_fila(55), go_fila(56, respuestas=0)),
        # La vista normal termina repitiendo la última, con los adheridos.
        go_catalogo("76", 2): go_pagina_catalogo(go_fila(56, respuestas=0)),
    })
    hilos = list(adaptador.hilos(FORO))
    assert [h.external_id for h in hilos] == ["55", "56"]
    assert hilos[0].revision == "12:2019-03-05T14:00:00"  # respuestas y último post en UTC
    assert hilos[0].fecha == datetime(2019, 3, 1, 13, 0)


def test_gameover_fila_incompleta_del_catalogo_se_deja_afuera(gameover):
    adaptador, _ = gameover({go_catalogo("76", 1): go_pagina_catalogo(
        '<li class="threadbit" id="thread_9"><a class="title">Sin datos</a></li>',
        go_fila(55, ultimo="fecha rota"), go_fila(56))})
    assert [h.external_id for h in adaptador.hilos(FORO)] == ["56"]


def test_gameover_plazo_vencido_entre_paginas_pide_el_corte(gameover):
    adaptador, sesion = gameover({go_catalogo("76", 1): go_pagina_catalogo(go_fila(55))}, plazo=ANTES)
    assert len(list(adaptador.hilos(FORO))) == 1
    assert isinstance(adaptador._corrida.corte, base.PlazoVencido)
    assert go_catalogo("76", 2) not in sesion.pedidos


def test_gameover_catalogo_que_falla_interrumpe_y_no_da_el_foro_por_cubierto(gameover):
    adaptador, _ = gameover({go_catalogo("76", 1): Respuesta(status=403)})
    assert list(adaptador.hilos(FORO)) == []
    assert isinstance(adaptador._corrida.corte, base.RecolectorInterrumpido)


def _con_rango(adaptador, creado, ultimo):
    adaptador._rango["55"] = (creado, ultimo)
    return adaptador


@pytest.mark.parametrize("creado, ultimo", [
    (datetime(2018, 1, 1), datetime(2018, 6, 1)),   # terminó antes de la ventana
    (datetime(2020, 6, 1), datetime(2020, 7, 1)),   # se creó después
])
def test_gameover_hilo_fuera_de_la_ventana_se_cierra_sin_abrirlo(gameover, creado, ultimo):
    adaptador, sesion = gameover()
    _con_rango(adaptador, creado, ultimo)
    assert adaptador.mensajes(HILO, VENTANA) == ([], True)
    assert sesion.pedidos == []


def test_gameover_camina_las_paginas_y_filtra_por_ventana(gameover):
    adaptador, _ = gameover({
        go_hilo("55", 1): go_pagina_hilo("55", go_post("15-12-2018, 10:00 AM", "viejo"),
                                         go_post("15-03-2019, 10:00 AM", "uno"), ultima=2),
        go_hilo("55", 2): go_pagina_hilo("55", go_post("16-03-2019, 10:00 AM", "dos"), ultima=2),
    })
    mensajes, completo = adaptador.mensajes(HILO, VENTANA)
    assert [t for t, _ in mensajes] == ["uno", "dos"] and completo


def test_gameover_corta_en_la_primera_pagina_posterior_a_la_ventana(gameover):
    adaptador, sesion = gameover({
        go_hilo("55", 1): go_pagina_hilo("55", go_post("15-03-2019, 10:00 AM"), ultima=3),
        go_hilo("55", 2): go_pagina_hilo("55", go_post("15-03-2020, 10:00 AM"), ultima=3),
    })
    assert adaptador.mensajes(HILO, VENTANA)[1] is True
    assert go_hilo("55", 3) not in sesion.pedidos


@pytest.mark.parametrize("pagina_2", [
    Respuesta(""),               # cuerpo vacío
    Respuesta(status=403),       # la fuente falla
])
def test_gameover_una_pagina_que_falta_deja_el_hilo_incompleto_y_guarda_lo_que_lleva(gameover, pagina_2):
    adaptador, _ = gameover({
        go_hilo("55", 1): go_pagina_hilo("55", go_post("15-03-2019, 10:00 AM", "uno"), ultima=2),
        go_hilo("55", 2): pagina_2,
    })
    mensajes, completo = adaptador.mensajes(HILO, VENTANA)
    assert [t for t, _ in mensajes] == ["uno"] and completo is False


def test_gameover_fecha_ilegible_deja_el_hilo_incompleto(gameover):
    adaptador, _ = gameover({go_hilo("55", 1): go_pagina_hilo(
        "55", go_post("15-03-2019, 10:00 AM", "uno"), go_post("fecha rota", "dos"))})
    mensajes, completo = adaptador.mensajes(HILO, VENTANA)
    assert len(mensajes) == 1 and completo is False


def test_gameover_si_cambia_el_html_no_informa_exito(gameover):
    """Una página 1 sin posts es que `div.post` dejó de matchear: darla por buena
    haría que el sitio deje de bajarse sin que nadie se entere."""
    adaptador, _ = gameover({go_hilo("55", 1): Respuesta("<div>otro html</div>")})
    assert adaptador.mensajes(HILO, VENTANA) == ([], False)


def test_gameover_plazo_vencido_a_mitad_del_hilo_devuelve_lo_que_lleva(gameover):
    adaptador, sesion = gameover({
        go_hilo("55", 1): go_pagina_hilo("55", go_post("15-03-2019, 10:00 AM", "uno"), ultima=2),
    }, plazo=ANTES)
    mensajes, completo = adaptador.mensajes(HILO, VENTANA)
    assert [t for t, _ in mensajes] == ["uno"] and completo is False
    assert go_hilo("55", 2) not in sesion.pedidos


def test_gameover_reintenta_los_errores_transitorios(gameover):
    adaptador, sesion = gameover({go_hilo("55", 1): [
        Respuesta(status=503), OSError("conexión reseteada"),
        go_pagina_hilo("55", go_post("15-03-2019, 10:00 AM", "uno"))]})
    assert adaptador.mensajes(HILO, VENTANA)[1] is True
    assert len(sesion.pedidos) == 3


def test_gameover_se_rinde_si_la_red_no_vuelve(gameover):
    adaptador, sesion = gameover({go_hilo("55", 1): [OSError("sin red")]})
    assert adaptador.mensajes(HILO, VENTANA) == ([], False)
    assert len(sesion.pedidos) == go.REINTENTOS_DE_RED + 1


def test_gameover_sanea_el_location_en_latin1():
    respuesta = Respuesta(headers={"Location": "forumdisplay.php?19-Acción"})
    go._sanear_location(respuesta)
    assert respuesta.headers["Location"] == "forumdisplay.php?19-Acci%F3n"


# ── UruguayMilitaria ─────────────────────────────────────────────────────────

AHORA_UM = {"Date": "Wed, 20 Mar 2019 12:00:00 GMT"}


def um_catalogo(n, pagina):
    return um.CATALOGO.format(base=um.BASE, n=n, p=pagina)


def um_hilo(t, pagina):
    return f"{um.ARCHIVE}?thread-{t}{'' if pagina == 1 else f'-{pagina}'}.html"


def um_fila(t, respuestas="12", ultimo="03-15-2019, 09:05 PM"):
    return (f'<tr><td><span id="tid_{t}">Hilo {t}</span></td><td><i class="fa-comments"></i> {respuestas}</td>'
            f'<td><span class="smalltext">{ultimo}</span></td></tr>')


def um_pagina_catalogo(*filas, migas=""):
    return Respuesta(f"<title>{um.PREFIJO_TITULO}Ejercito Nacional</title>"
                     f'<fieldset class="breadcrumb">{migas}</fieldset><table>{"".join(filas)}</table>',
                     headers=AHORA_UM)


def um_post(fecha, texto="hola"):
    return f'<div class="post"><div class="dateline">{fecha}</div><div class="message">{texto}</div></div>'


def um_pagina_hilo(*posts, actual=1, ultima=1):
    if ultima == 1:
        return Respuesta("".join(posts), headers=AHORA_UM)
    enlaces = "".join(f"<strong>{p}</strong>" if p == actual else f"<a>{p}</a>" for p in range(1, ultima + 1))
    return Respuesta(f'<div class="multipage">{enlaces}</div>' + "".join(posts), headers=AHORA_UM)


@pytest.fixture
def militaria(corrida):
    def armar(rutas=None, plazo=None):
        cliente = um.ClienteUruguayMilitaria(LOG, pausa=0)
        cliente._ses = SesionFalsa(rutas)
        return um_adaptador.AdaptadorUruguayMilitaria(cliente, corrida(plazo)), cliente._ses
    return armar


FORO_UM = base.Foro(1, "fid=5", "Sin nombre")
HILO_UM = base.Hilo("10", "Hilo 10")


def test_militaria_nombra_el_foro_con_su_ruta(militaria):
    """Hay tres «Ejercito Nacional» y son temas distintos."""
    migas = ('<a class="crumb" href="forumdisplay.php?fid=2">Pasado</a>'
             '<a class="crumb" href="forumdisplay.php?fid=5">Ejercito Nacional</a>')
    adaptador, _ = militaria({um_catalogo("5", 1): um_pagina_catalogo(migas=migas)})
    assert adaptador.resolver(FORO_UM).nombre == "Pasado / Ejercito Nacional"


@pytest.mark.parametrize("rutas", [
    {},                                                          # 404
    {um_catalogo("5", 1): Respuesta("<title>Otra cosa</title>")},  # no es un foro
    {um_catalogo("5", 1): Respuesta(status=403)},                  # la fuente falla
])
def test_militaria_foro_que_no_se_puede_resolver(militaria, rutas):
    adaptador, _ = militaria(rutas)
    assert adaptador.resolver(FORO_UM) is None


def test_militaria_catalogo_descarta_los_movidos_y_corta_cuando_se_repite(militaria):
    adaptador, _ = militaria({
        um_catalogo("5", 1): um_pagina_catalogo(um_fila(10), um_fila(11, respuestas="-"),
                                                um_fila(12, ultimo="hace 5 minutos")),
        um_catalogo("5", 2): um_pagina_catalogo(um_fila(10)),  # pasado el final repite la 1
    })
    hilos = list(adaptador.hilos(FORO_UM))
    assert [h.external_id for h in hilos] == ["10", "12"]
    assert hilos[0].revision == "12:2019-03-15T21:05:00"
    # Sin hora va `reciente`: resolverlo contra el reloj reabriría el hilo solo.
    assert hilos[1].revision == "12:reciente"
    assert adaptador._cli.filas_descartadas == 1


def test_militaria_plazo_vencido_y_catalogo_que_falla_piden_el_corte(militaria):
    adaptador, _ = militaria({um_catalogo("5", 1): um_pagina_catalogo(um_fila(10))}, plazo=ANTES)
    list(adaptador.hilos(FORO_UM))
    assert isinstance(adaptador._corrida.corte, base.PlazoVencido)

    adaptador, _ = militaria({um_catalogo("5", 1): Respuesta(status=403)})
    assert list(adaptador.hilos(FORO_UM)) == []
    assert isinstance(adaptador._corrida.corte, base.RecolectorInterrumpido)


def test_militaria_hilo_viejo_se_cierra_sin_abrirlo(militaria):
    adaptador, sesion = militaria()
    adaptador._ultimo["10"] = datetime(2018, 1, 1)
    assert adaptador.mensajes(HILO_UM, VENTANA) == ([], True)
    assert sesion.pedidos == []


def test_militaria_camina_y_filtra_por_ventana(militaria):
    adaptador, _ = militaria({
        um_hilo("10", 1): um_pagina_hilo(um_post("03-15-2018, 09:05 PM", "viejo"),
                                         um_post("03-15-2019, 09:05 PM", "uno"), ultima=2),
        um_hilo("10", 2): um_pagina_hilo(um_post("03-16-2019, 09:05 PM", "dos"), actual=2, ultima=2),
    })
    mensajes, completo = adaptador.mensajes(HILO_UM, VENTANA)
    assert [t for t, _ in mensajes] == ["uno", "dos"] and completo


def test_militaria_un_hilo_que_no_existe_se_da_por_cerrado(militaria):
    adaptador, _ = militaria({um_hilo("10", 1): Respuesta(
        '<div id="content"><div class="error">El tema especificado no existe.</div></div>')})
    assert adaptador.mensajes(HILO_UM, VENTANA) == ([], True)
    assert adaptador.metricas()["hilos_inexistentes"] == 1


def test_militaria_otro_error_del_archive_deja_el_hilo_incompleto(militaria):
    adaptador, _ = militaria({um_hilo("10", 1): Respuesta(
        '<div id="content"><div class="error">No tenés permiso.</div></div>')})
    assert adaptador.mensajes(HILO_UM, VENTANA) == ([], False)


def test_militaria_si_vuelve_otra_pagina_no_reinserta_mensajes(militaria):
    """Pasado el final, el archive devuelve la 1 con 200: pasa si el hilo se achica."""
    adaptador, _ = militaria({
        um_hilo("10", 1): um_pagina_hilo(um_post("03-15-2019, 09:05 PM", "uno"), ultima=2),
        um_hilo("10", 2): um_pagina_hilo(um_post("03-15-2019, 09:05 PM", "uno"), actual=1, ultima=2),
    })
    mensajes, completo = adaptador.mensajes(HILO_UM, VENTANA)
    assert [t for t, _ in mensajes] == ["uno"] and completo is False


def test_militaria_mensaje_reciente_sin_hora_deja_el_hilo_para_mañana(militaria):
    """`hace 5 minutos` no se puede fechar: mañana dice `Ayer, HH:MM` y entra exacto."""
    adaptador, _ = militaria({um_hilo("10", 1): um_pagina_hilo(
        um_post("03-15-2019, 09:05 PM", "uno"), um_post("hace 5 minutos", "dos"))})
    mensajes, completo = adaptador.mensajes(HILO_UM, VENTANA)
    assert [t for t, _ in mensajes] == ["uno"] and completo is False
    assert adaptador.metricas()["mensajes_sin_hora"] == 1


def test_militaria_si_cambia_el_html_no_informa_exito(militaria):
    adaptador, _ = militaria({um_hilo("10", 1): Respuesta("<div>otro html</div>", headers=AHORA_UM)})
    assert adaptador.mensajes(HILO_UM, VENTANA) == ([], False)


def test_militaria_plazo_vencido_devuelve_lo_que_lleva(militaria):
    adaptador, _ = militaria({um_hilo("10", 1): um_pagina_hilo(um_post("03-15-2019, 09:05 PM", "uno"), ultima=2)},
                             plazo=ANTES)
    mensajes, completo = adaptador.mensajes(HILO_UM, VENTANA)
    assert [t for t, _ in mensajes] == ["uno"] and completo is False


def _um_hilo_largo(paginas, primera_en_ventana):
    """Un hilo de `paginas` páginas donde la ventana arranca en `primera_en_ventana`."""
    rutas = {}
    for p in range(1, paginas + 1):
        anio = 2019 if p >= primera_en_ventana else 2018
        rutas[um_hilo("10", p)] = um_pagina_hilo(
            um_post(f"03-15-{anio}, 09:05 PM", f"p{p}"), actual=p, ultima=paginas)
    return rutas


def test_militaria_hilo_largo_se_bisecta_sin_perder_mensajes(militaria):
    adaptador, sesion = militaria(_um_hilo_largo(40, 30))
    mensajes, completo = adaptador.mensajes(HILO_UM, VENTANA)
    assert [t for t, _ in mensajes] == [f"p{p}" for p in range(30, 41)] and completo
    assert len(sesion.pedidos) < 25  # caminando serían 40
    assert adaptador.metricas()["hilos_por_biseccion"] == 1


def test_militaria_pagina_que_no_responde_al_bisecar_vuelve_a_caminar_desde_la_primera(militaria):
    rutas = _um_hilo_largo(40, 15)
    del rutas[um_hilo("10", 21)]  # la primera que mira la bisección: 404
    adaptador, sesion = militaria(rutas)
    mensajes, completo = adaptador.mensajes(HILO_UM, VENTANA)
    # Camina desde la 1 y al llegar a la 21 no da el hilo por completo.
    assert um_hilo("10", 2) in sesion.pedidos
    assert [t for t, _ in mensajes] == [f"p{p}" for p in range(15, 21)] and completo is False


def test_militaria_plazo_vencido_bisecando_no_da_nada_por_completo(militaria):
    adaptador, _ = militaria(_um_hilo_largo(40, 30), plazo=ANTES)
    assert adaptador.mensajes(HILO_UM, VENTANA) == ([], False)


def test_militaria_reintenta_y_se_rinde(militaria):
    adaptador, sesion = militaria({um_hilo("10", 1): [
        Respuesta(status=503), OSError("reset"), um_pagina_hilo(um_post("03-15-2019, 09:05 PM", "uno"))]})
    assert adaptador.mensajes(HILO_UM, VENTANA)[1] is True
    assert len(sesion.pedidos) == 3

    adaptador, sesion = militaria({um_hilo("10", 1): [OSError("sin red")]})
    assert adaptador.mensajes(HILO_UM, VENTANA) == ([], False)
    assert len(sesion.pedidos) == um.REINTENTOS_DE_RED + 1


# ── ForoBolso ────────────────────────────────────────────────────────────────

def fb_ms(*fecha):
    return int(datetime(*fecha, tzinfo=timezone.utc).timestamp() * 1000)


def fb_url(ruta):
    return f"{fb.BASE}{ruta}"


def fb_post(*fecha, texto="<p>hola</p>"):
    return {"content": texto, "timestamp": fb_ms(*fecha)}


@pytest.fixture
def forobolso(corrida):
    def armar(rutas=None, plazo=None):
        cliente = fb.ClienteForoBolso(LOG, pausa=0)
        cliente._ses = SesionFalsa(rutas)
        return fb_adaptador.AdaptadorForoBolso(cliente, corrida(plazo)), cliente._ses
    return armar


FORO_FB = base.Foro(1, "c-25", "Sin nombre")
HILO_FB = base.Hilo("7", "Hilo 7")


def _pagina_fb(*posts, postcount=None):
    return Respuesta(datos={"postcount": postcount or len(posts), "posts": list(posts)})


def _hilo_largo_fb(paginas, primera_en_ventana):
    rutas = {}
    for p in range(1, paginas + 1):
        anio = 2019 if p >= primera_en_ventana else 2018
        rutas[fb_url(f"/api/topic/7?page={p}")] = _pagina_fb(
            fb_post(anio, 3, 15, texto=f"<p>p{p}</p>"), postcount=paginas * fb.POSTS_POR_PAGINA)
    return rutas


def test_forobolso_resuelve_decodificado_y_catalogo_paginado(forobolso):
    adaptador, _ = forobolso({
        fb_url("/api/category/25?page=1"): Respuesta(datos={
            "name": "Taller &#x2F; Proyectos", "pagination": {"pageCount": 2},
            "topics": [{"tid": 7, "title": "Hilo", "postcount": 3, "timestamp": fb_ms(2019, 1, 5),
                        "lastposttime": fb_ms(2019, 2, 5)},
                       {"tid": 8, "deleted": 1, "title": "[[topic:topic-is-deleted]]"}]}),
        fb_url("/api/category/25?page=2"): Respuesta(datos={
            "name": "x", "pagination": {"pageCount": 2},
            "topics": [{"tid": 9, "title": "Otro", "postcount": 0}]}),
    })
    assert adaptador.resolver(FORO_FB).nombre == "Taller / Proyectos"
    hilos = list(adaptador.hilos(FORO_FB))
    assert [h.external_id for h in hilos] == ["7", "9"]  # el borrado no entra
    assert hilos[0].revision.startswith("3:2019-02-")


def test_forobolso_foro_que_no_se_puede_resolver(forobolso):
    adaptador, _ = forobolso()
    assert adaptador.resolver(FORO_FB) is None                              # 404
    assert adaptador.resolver(FORO_FB._replace(external_id="abc")) is None  # id mal escrito
    adaptador, _ = forobolso({fb_url("/api/category/25?page=1"): Respuesta(status=403)})
    assert adaptador.resolver(FORO_FB) is None                              # la fuente falla


def test_forobolso_catalogo_que_falla_o_se_vence_pide_el_corte(forobolso):
    adaptador, _ = forobolso({fb_url("/api/category/25?page=1"): Respuesta(status=403)})
    assert list(adaptador.hilos(FORO_FB)) == []
    assert isinstance(adaptador._corrida.corte, base.RecolectorInterrumpido)

    adaptador, _ = forobolso({fb_url("/api/category/25?page=1"): Respuesta(datos={
        "topics": [{"tid": 7, "title": "x", "postcount": 1}], "pagination": {"pageCount": 2}})}, plazo=ANTES)
    list(adaptador.hilos(FORO_FB))
    assert isinstance(adaptador._corrida.corte, base.PlazoVencido)


@pytest.mark.parametrize("rango", [
    (0, None, None),                                      # sin posts
    (3, datetime(2017, 1, 1), datetime(2018, 1, 1)),      # terminó antes de la ventana
    (3, datetime(2020, 6, 1), datetime(2020, 7, 1)),      # se creó después
])
def test_forobolso_hilo_que_no_puede_tener_nada_no_se_abre(forobolso, rango):
    adaptador, sesion = forobolso()
    adaptador._rango["7"] = rango
    assert adaptador.mensajes(HILO_FB, VENTANA) == ([], True)
    assert sesion.pedidos == []


def test_forobolso_hilo_borrado_o_sin_acceso_se_da_por_cerrado(forobolso):
    adaptador, _ = forobolso({fb_url("/api/topic/7?page=1"): Respuesta(status=401)})
    assert adaptador.mensajes(HILO_FB, VENTANA) == ([], True)
    assert adaptador.metricas()["hilos_inexistentes"] == 1


def test_forobolso_hilo_largo_se_bisecta_sin_perder_mensajes(forobolso):
    adaptador, sesion = forobolso(_hilo_largo_fb(40, 30))
    mensajes, completo = adaptador.mensajes(HILO_FB, VENTANA)
    assert [t for t, _ in mensajes] == [f"p{p}" for p in range(30, 41)] and completo
    assert len(sesion.pedidos) < 25


def test_forobolso_pagina_que_no_responde_al_bisecar_vuelve_a_caminar_desde_la_primera(forobolso):
    rutas = _hilo_largo_fb(40, 15)
    del rutas[fb_url("/api/topic/7?page=21")]  # la primera que mira la bisección: 404
    adaptador, sesion = forobolso(rutas)
    mensajes, completo = adaptador.mensajes(HILO_FB, VENTANA)
    assert fb_url("/api/topic/7?page=2") in sesion.pedidos
    assert [t for t, _ in mensajes] == [f"p{p}" for p in range(15, 21)] and completo is False


def test_forobolso_pagina_que_falta_o_vacia_deja_el_hilo_incompleto(forobolso):
    adaptador, _ = forobolso({fb_url("/api/topic/7?page=1"): _pagina_fb(fb_post(2019, 3, 15), postcount=40)})
    mensajes, completo = adaptador.mensajes(HILO_FB, VENTANA)
    assert len(mensajes) == 1 and completo is False

    adaptador, _ = forobolso({fb_url("/api/topic/7?page=1"): Respuesta(datos={"postcount": 3, "posts": []})})
    assert adaptador.mensajes(HILO_FB, VENTANA) == ([], False)


def test_forobolso_post_sin_fecha_deja_el_hilo_incompleto(forobolso):
    adaptador, _ = forobolso({fb_url("/api/topic/7?page=1"): _pagina_fb(
        fb_post(2019, 3, 15), {"content": "<p>sin fecha</p>", "timestamp": None})})
    mensajes, completo = adaptador.mensajes(HILO_FB, VENTANA)
    assert len(mensajes) == 1 and completo is False


def test_forobolso_corta_en_la_pagina_posterior_y_por_plazo(forobolso):
    rutas = {fb_url("/api/topic/7?page=1"): _pagina_fb(fb_post(2019, 3, 15), postcount=60),
             fb_url("/api/topic/7?page=2"): _pagina_fb(fb_post(2020, 3, 15), postcount=60)}
    adaptador, sesion = forobolso(rutas)
    assert adaptador.mensajes(HILO_FB, VENTANA)[1] is True
    assert fb_url("/api/topic/7?page=3") not in sesion.pedidos

    adaptador, _ = forobolso(rutas, plazo=ANTES)
    mensajes, completo = adaptador.mensajes(HILO_FB, VENTANA)
    assert len(mensajes) == 1 and completo is False


def test_forobolso_reintenta_y_lee_los_errores(forobolso):
    ruta = fb_url("/api/topic/7?page=1")
    adaptador, sesion = forobolso({ruta: [Respuesta(status=429), OSError("reset"), _pagina_fb(fb_post(2019, 3, 15))]})
    assert adaptador.mensajes(HILO_FB, VENTANA)[1] is True
    assert len(sesion.pedidos) == 3 and adaptador.metricas()["reintentos"] == 2

    adaptador, sesion = forobolso({ruta: [OSError("sin red")]})
    assert adaptador.mensajes(HILO_FB, VENTANA) == ([], False)
    assert len(sesion.pedidos) == fb.REINTENTOS_DE_RED + 1

    adaptador, _ = forobolso({ruta: Respuesta("no es json")})  # 200 ilegible
    assert adaptador.mensajes(HILO_FB, VENTANA) == ([], False)
