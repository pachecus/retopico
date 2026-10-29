"""Cómo cada scraper trata el texto que trae la fuente, con respuestas simuladas
(HTML del foro, JSON de la API) en vez de pedidos de verdad.

Los casos salen de lo que se encontró en los mensajes reales del snapshot 2019.
Lo que hoy no se trata bien está marcado `xfail(strict=True)`: el test describe
lo esperado y, el día que se corrija, falla para avisar que hay que sacar la marca.
"""

import re
from datetime import datetime

import pytest
from bs4 import BeautifulSoup

from lib.scrapers.forobolso import cliente as forobolso
from lib.scrapers.gameover import cliente as gameover
from lib.scrapers.montevideoportal import cliente as mvd
from lib.scrapers.reddit import cliente as reddit
from lib.scrapers.uruguaymilitaria import cliente as militaria


def sin_saltos_triples(texto):
    return not re.search(r"\n{3,}", texto)


# ── ForoBolso (API de NodeBB, HTML en `content`) ─────────────────────────────

def test_forobolso_saca_la_cita_y_su_atribucion():
    html = ('<p><a href="/user/juan">@juan</a> dijo en <a href="/post/9">Hilo</a>:</p>'
            '<blockquote><p>lo que dijo juan</p></blockquote><p>Mi respuesta</p>')
    assert forobolso.limpiar(html) == "Mi respuesta"


def test_forobolso_sin_enlace_no_es_atribucion():
    # "dijo en" sin el enlace al post es texto de la persona: se queda.
    html = "<p>Hola, dijo en la tele</p><blockquote>cita</blockquote><p>fin</p>"
    assert forobolso.limpiar(html) == "Hola, dijo en la tele\nfin"


def test_forobolso_separa_bloques_y_decodifica_entidades():
    assert forobolso.limpiar("<p>fin<br>linea</p><ul><li>uno</li><li>dos</li></ul>") == "fin\nlinea\nuno\ndos"
    assert forobolso.limpiar("<p>Tom &amp; Jerry &lt;3 &quot;ok&quot;</p>") == 'Tom & Jerry <3 "ok"'


def test_forobolso_colapsa_parrafos_vacios():
    assert forobolso.limpiar("<p>a</p><p></p><p></p><p></p><p>b</p>") == "a\n\nb"


def test_forobolso_un_tweet_embebido_queda_vacio():
    assert forobolso.limpiar('<blockquote class="twitter-tweet"><p>tweet</p></blockquote>') == ""


def test_forobolso_rearma_emojis_partidos():
    assert forobolso.recomponer("😊") == "😊"
    assert forobolso.recomponer("solo \ud83d") == "solo "


def test_forobolso_posts_cuenta_cada_descarte():
    posts, borrados, vacios, sin_fecha = forobolso.ClienteForoBolso.posts({"posts": [
        {"deleted": 1, "timestamp": 1556000000000, "content": "<p>x</p>"},
        {"timestamp": None, "content": "<p>sin fecha</p>"},
        {"timestamp": 1556000000000, "content": "<blockquote>sólo una cita</blockquote>"},
        {"timestamp": 1556000000999, "content": "<p>bien</p>"},
    ]})
    # Sin milisegundos: `date_m` no los guarda y el mensaje volvería a entrar.
    assert posts == [("bien", datetime(2019, 4, 23, 6, 13, 20))]
    assert (borrados, vacios, sin_fecha) == (1, 1, 1)


@pytest.mark.parametrize("escrito, numero", [("25", "25"), ("c-25", "25"), ("cid=25", "25"), ("abc", None)])
def test_forobolso_numero_de_categoria(escrito, numero):
    assert forobolso.numero_de_categoria(escrito) == numero


# ── GameOver (HTML del archive de vBulletin) ─────────────────────────────────

def _post_gameover(fecha, cuerpo):
    return (f'<div class="post"><div class="posttop"><div class="date">{fecha}</div></div>'
            f'<div class="posttext">{cuerpo}</div></div>')


def _posts_gameover(*posts):
    return gameover.ClienteGameOver.posts(BeautifulSoup("".join(posts), "html.parser"))


def test_gameover_lee_texto_y_fecha_del_archive():
    posts, ilegibles = _posts_gameover(
        _post_gameover("15-03-2019, 09:05 PM", "Hola gente<br />\nChau &#55357;&#56842;"),
        _post_gameover("fecha rota", "x"))
    assert ilegibles == 1
    texto, momento = posts[0]
    assert texto.startswith("Hola gente") and texto.endswith("Chau 😊")
    assert momento == datetime(2019, 3, 16, 0, 5)  # 21:05 en Uruguay es 00:05 UTC


@pytest.mark.parametrize("escrito, utc", [
    ("01-01-2019, 12:30 AM", datetime(2019, 1, 1, 3, 30)),
    ("01-01-2019, 12:30 PM", datetime(2019, 1, 1, 15, 30)),
    ("Hoy, 10:00 PM", datetime(2019, 5, 2, 1, 0)),
    ("Ayer, 10:00 AM", datetime(2019, 4, 30, 13, 0)),
    ("sin fecha", None),
])
def test_gameover_fechas_en_hora_uruguaya(escrito, utc):
    assert gameover.fecha(escrito, datetime(2019, 5, 1, 12)) == utc


@pytest.mark.xfail(strict=True, reason=(
    "GameOver no colapsa los saltos de línea: get_text('\\n') suma uno por cada <br> además de "
    "los del HTML. En el snapshot 2019, 9.322 de 14.416 mensajes tienen 3 o más seguidos "
    "(ForoBolso sí los colapsa)."))
def test_gameover_colapsa_los_saltos_de_linea():
    posts, _ = _posts_gameover(_post_gameover("15-03-2019, 09:05 PM", "Hola<br />\n<br />\n<br />\nchau"))
    assert sin_saltos_triples(posts[0][0])


@pytest.mark.xfail(strict=True, reason=(
    "GameOver deja '&amp;' dentro de las URLs: el archive las trae escapadas dos veces y se "
    "decodifica una sola. Pasa en 77 mensajes del snapshot 2019."))
def test_gameover_decodifica_las_urls_escapadas_dos_veces():
    posts, _ = _posts_gameover(_post_gameover(
        "15-03-2019, 09:05 PM", "https://www.youtube.com/watch?v=x&amp;amp;feature=youtu.be"))
    assert posts[0][0] == "https://www.youtube.com/watch?v=x&feature=youtu.be"


def test_gameover_ultima_pagina_del_hilo():
    html = ('<div id="pagenumbers"><a href="t-55-p-2.html">2</a><a href="t-55-p-7.html">7</a>'
            '<a href="t-99-p-40.html">otro hilo</a></div>')
    assert gameover.ClienteGameOver.ultima_pagina(BeautifulSoup(html, "html.parser"), "55") == 7
    assert gameover.ClienteGameOver.ultima_pagina(BeautifulSoup("<div></div>", "html.parser"), "55") == 1


# ── UruguayMilitaria (HTML del archive de MyBB) ──────────────────────────────

def _posts_militaria(*cuerpos, ahora=datetime(2019, 3, 20)):
    html = "".join(f'<div class="post"><div class="dateline">03-15-2019, 09:05 PM</div>'
                   f'<div class="message">{c}</div></div>' for c in cuerpos)
    return militaria.ClienteUruguayMilitaria.posts(militaria.Pagina(BeautifulSoup(html, "html.parser"), ahora))


def test_militaria_saca_las_citas():
    posts, ilegibles, vacios = _posts_militaria(
        "<blockquote>Cita de Pepe: lo que dijo</blockquote>Mi opinión",
        "<blockquote>sólo una cita</blockquote>")
    assert [texto for texto, _ in posts] == ["Mi opinión"]
    assert (ilegibles, vacios) == (0, 1)


@pytest.mark.parametrize("escrito, esperado", [
    ("03-15-2019, 09:05 PM", datetime(2019, 3, 15, 21, 5)),  # en UTC, mes primero
    ("Hoy, 08:00 AM", datetime(2019, 3, 20, 8, 0)),
    ("Ayer, 08:00 AM", datetime(2019, 3, 19, 8, 0)),
    ("hace 5 minutos", militaria.RECIENTE),
    ("cualquier cosa", None),
])
def test_militaria_fechas(escrito, esperado):
    assert militaria.fecha(escrito, datetime(2019, 3, 20, 12)) == esperado


@pytest.mark.xfail(strict=True, reason=(
    "UruguayMilitaria no colapsa los saltos de línea, igual que GameOver: en el snapshot 2019, "
    "1.303 de 3.454 mensajes tienen 3 o más seguidos."))
def test_militaria_colapsa_los_saltos_de_linea():
    posts, _, _ = _posts_militaria("Mi opinión<br />\n<br />\n<br />\notra línea")
    assert sin_saltos_triples(posts[0][0])


# ── Montevideo Portal (JSON de comentarios con HTML adentro) ─────────────────

def test_mvd_deja_el_nick_de_la_mencion_y_decodifica():
    crudo = 'Hola <a href="/perfil">@Juan</a>,<br>mirá &quot;esto&quot; &amp; aquello'
    assert mvd.limpiar(crudo) == 'Hola @Juan,\nmirá "esto" & aquello'


def test_mvd_fecha_en_hora_uruguaya():
    assert mvd.momento("15/03/2019 21:05:07") == datetime(2019, 3, 16, 0, 5, 7)
    assert mvd.momento("15-03-2019") is None


def test_mvd_seccion_y_titulo_desde_la_url():
    url = "https://www.montevideo.com.uy/Noticias/Justicia-imputo-a-Ruzok-uc963673?x=1"
    assert mvd.seccion_de_url(url) == "Noticias"
    assert mvd.titulo_de_slug(url) == "Justicia imputo a Ruzok"
    assert mvd.titulo_de_slug("https://www.montevideo.com.uy/") is None


@pytest.mark.xfail(strict=True, reason=(
    "Montevideo Portal saca las etiquetas antes de decodificar las entidades, así que una "
    "etiqueta escrita escapada (&lt;b&gt;) vuelve como <b> literal. Hay casos en el snapshot 2019."))
def test_mvd_no_reintroduce_etiquetas_escapadas():
    assert "<b>" not in mvd.limpiar("&lt;b&gt;negrita&lt;/b&gt;")


@pytest.mark.xfail(strict=True, reason=(
    "Montevideo Portal saca etiquetas con la regex <[^>]+>: un '<' de la persona (un <3) se "
    "lleva todo hasta el próximo '>'. 'te quiero <3 mucho y vos? >:(' queda 'te quiero :('."))
def test_mvd_no_pierde_texto_con_un_menor_suelto():
    assert mvd.limpiar("te quiero <3 mucho y vos? >:(") == "te quiero <3 mucho y vos? >:("


# ── Reddit (JSON de Arctic Shift) ────────────────────────────────────────────

def _comentario(body, **extra):
    return {"id": "c1", "created_utc": 1556000000, "link_id": "t3_p1", "body": body, **extra}


def test_reddit_comentario_y_su_post():
    c = reddit.comentario_de(_comentario("  hola  "))
    assert (c.texto, c.post_id, c.fecha) == ("hola", "p1", datetime(2019, 4, 23, 6, 13, 20))


@pytest.mark.parametrize("body", ["[deleted]", "[removed]", "", "   "])
def test_reddit_descarta_borrados_y_vacios(body):
    assert reddit.comentario_de(_comentario(body)) is None


def test_reddit_post_borrado_conserva_el_hilo():
    post = reddit.post_de({"id": "p1", "created_utc": 1556000000, "title": " Título ", "selftext": "[removed]"})
    assert (post.titulo, post.selftext) == ("Título", "")
    assert reddit.post_de({"id": "p1"}) is None


@pytest.mark.xfail(strict=True, reason=(
    "Reddit guarda '&#x200B;' literal: el editor de Reddit lo mete como espacio invisible y "
    "nadie lo decodifica. Está en 4.666 mensajes del snapshot 2019."))
def test_reddit_saca_el_espacio_invisible_escrito_como_entidad():
    assert "&#x200B;" not in reddit.comentario_de(_comentario("&#x200B;\n\nhola")).texto
