"""Una corrida de scraping entera contra la base de prueba, con la fuente simulada.

ForoBolso pasa por `ejecutar()` igual que lo llama el orquestador; sólo se cambia
el pedido HTTP (`ClienteForoBolso._pedir`) por respuestas armadas a mano. Así se
prueba el camino completo del texto: el JSON de la fuente, la limpieza, la ventana,
la reconciliación y lo que queda en `messages`.
"""

from collections import Counter
from datetime import datetime

import pytest

from conftest import nombre_unico
from fuente_nodebb import ID_FOROBOLSO, FuenteFalsa, foro_de_prueba, mensajes_del_foro, post  # noqa: F401
from lib.db_manager import crud
from lib.db_manager.models import Forum, Message
from lib.scrapers import base
from lib.scrapers.forobolso import adaptador as forobolso

pytestmark = pytest.mark.db


@pytest.fixture
def correr_forobolso(monkeypatch):
    from lib.db_manager.database import SessionLocal
    from lib.joblog import JobLog

    def correr(fuente):
        fuente.conectar(monkeypatch)
        with SessionLocal() as sesion:
            forobolso.ejecutar(sesion, ID_FOROBOLSO, JobLog("tests", "forobolso"))
    return correr


def test_la_corrida_guarda_el_texto_limpio(session, foro_de_prueba, correr_forobolso):
    id_f, categoria = foro_de_prueba
    # En orden cronológico, como los da NodeBB: el hilo arrancó antes de la ventana.
    fuente = FuenteFalsa(categoria, "Categoría &amp; prueba", {"801": [
        post("<p>Fuera de la ventana del corpus</p>", 2025, 6, 1, 12),
        post("<p>Arranco el hilo: el partido de ayer estuvo tremendo, ganamos bien</p>", 2026, 3, 1, 12),
        post('<p><a href="/user/ana">@ana</a> dijo en <a href="/post/1">Hilo</a>:</p>'
              "<blockquote><p>el partido de ayer</p></blockquote>"
              "<p>Totalmente de acuerdo, &quot;tremendo&quot; partido</p>", 2026, 3, 1, 13),
        post("<p>borrado</p>", 2026, 3, 1, 14, deleted=1),
    ]})
    correr_forobolso(fuente)

    guardados = mensajes_del_foro(session, id_f)
    assert [texto for texto, _, _ in guardados] == [
        "Arranco el hilo: el partido de ayer estuvo tremendo, ganamos bien",
        'Totalmente de acuerdo, "tremendo" partido',
    ]
    assert guardados[0][1] == datetime(2026, 3, 1, 12)
    assert all(idioma == "es" for _, _, idioma in guardados)
    # El foro quedó con el nombre de la fuente, decodificado, y cubierto.
    foro = session.get(Forum, id_f)
    assert foro.name_f == "Categoría & prueba"
    assert foro.last_update_f is not None


def test_releer_el_hilo_no_duplica_y_agrega_lo_nuevo(session, foro_de_prueba, correr_forobolso):
    id_f, categoria = foro_de_prueba
    posts = [post("<p>Primer mensaje del hilo</p>", 2026, 3, 1, 12),
             # Dos personas escriben lo mismo en el mismo segundo: son dos mensajes.
             post("<p>jaja</p>", 2026, 3, 1, 13), post("<p>jaja</p>", 2026, 3, 1, 13)]
    correr_forobolso(FuenteFalsa(categoria, "Prueba", {"802": posts}))
    assert len(mensajes_del_foro(session, id_f)) == 3

    # Llega un post nuevo: cambia la revisión, se relee el hilo y entra sólo ese.
    posts.append(post("<p>Mensaje nuevo</p>", 2026, 3, 2, 9))
    correr_forobolso(FuenteFalsa(categoria, "Prueba", {"802": posts}))
    session.rollback()  # REPEATABLE READ: sin cerrar la transacción no se ve lo nuevo
    textos = [t for t, _, _ in mensajes_del_foro(session, id_f)]
    assert Counter(textos) == Counter(["Primer mensaje del hilo", "jaja", "jaja", "Mensaje nuevo"])


def test_un_hilo_sin_cambios_no_se_vuelve_a_abrir(foro_de_prueba, correr_forobolso):
    _, categoria = foro_de_prueba
    hilos = {"803": [post("<p>Hola</p>", 2026, 3, 1, 12)]}
    correr_forobolso(FuenteFalsa(categoria, "Prueba", hilos))
    segunda = FuenteFalsa(categoria, "Prueba", hilos)
    correr_forobolso(segunda)
    assert not any(p.startswith("/api/topic/") for p in segunda.pedidos)


# ── crud.insertar_mensajes, directo ──────────────────────────────────────────

VENTANA = (datetime(2026, 1, 1, 3), datetime(2027, 1, 1, 3))


@pytest.fixture
def hilo(session, foro_de_prueba):
    """Un hilo nuevo en la sesión del test: se descarta con su rollback.

    El rollback va acá y no en el de `session`: tiene que pasar antes de que
    `foro_de_prueba` borre el foro, o ese DELETE espera el lock del hilo.
    """
    id_f, _ = foro_de_prueba
    yield crud.crear_hilo(session, id_f, nombre_unico("hilo"), "Hilo de prueba", None)
    session.rollback()


def _insertar(session, id_t, mensajes, existentes=None, **kw):
    return crud.insertar_mensajes(session, id_t, mensajes, existentes or Counter(), VENTANA, **kw)


def test_insertar_compara_cantidades_y_respeta_la_ventana(session, hilo):
    cuando = datetime(2026, 5, 1, 12)
    mensajes = [("hola", cuando)] * 3 + [("viejo", datetime(2025, 5, 1))]
    assert _insertar(session, hilo, mensajes, Counter({("hola", cuando): 2})) == 1


def test_insertar_cambia_las_imagenes_incrustadas_y_lo_cuenta(session, hilo):
    contadores = {}
    texto = "mirá esto ![x](data:image/png;base64,iVBORw0KGgoAAAANSUhEUg==) jaja"
    assert _insertar(session, hilo, [(texto, datetime(2026, 5, 1))], contadores=contadores) == 1
    guardado = session.query(Message.message_m).filter(Message.id_t == hilo).scalar()
    assert "base64" not in guardado and "[imagen]" in guardado
    assert contadores["imagenes_sacadas"] == 1


def test_insertar_recorta_un_mensaje_que_no_entra(session, hilo):
    contadores = {}
    _insertar(session, hilo, [("a" * (crud.MAX_BYTES_MENSAJE + 10), datetime(2026, 5, 1))],
              contadores=contadores)
    guardado = session.query(Message.message_m).filter(Message.id_t == hilo).scalar()
    assert len(guardado.encode("utf-8")) <= crud.MAX_BYTES_MENSAJE
    assert contadores["mensajes_recortados"] == 1


def test_insertar_descarta_los_vacios(session, hilo):
    assert _insertar(session, hilo, [("", datetime(2026, 5, 1)), ("   \n ", datetime(2026, 5, 1))]) == 0


@pytest.mark.xfail(strict=True, reason=(
    "Un mensaje hecho sólo de caracteres invisibles (espacio de ancho cero) pasa el "
    "`strip()` y se guarda: en el snapshot 2019 hay uno de YouTube y uno de Reddit que la "
    "base compara igual a ''."))
def test_insertar_descarta_los_que_solo_tienen_invisibles(session, hilo):
    assert _insertar(session, hilo, [("​​", datetime(2026, 5, 1))]) == 0


def test_insertar_detecta_el_idioma_de_lo_que_inserta(session, hilo):
    from lib.scrapers import lang_detect

    _insertar(session, hilo, [("Mañana llueve todo el día en Montevideo, llevá paraguas",
                               datetime(2026, 5, 1))], idioma_de=lang_detect.detectar)
    idioma, probabilidad = (session.query(Message.language_m, Message.language_probability_m)
                            .filter(Message.id_t == hilo).one())
    assert idioma == "es" and probabilidad > 0.5


# ── Corrida: plazo y salidas ─────────────────────────────────────────────────

def test_al_dia_pide_marca_ventana_y_misma_revision():
    corrida = base.Corrida(session=None, log=None, ventana=VENTANA,
                           ventana_cambiada=datetime(2026, 1, 1), plazo=None)
    assert corrida.al_dia(datetime(2026, 2, 1), "5:x", "5:x")
    assert not corrida.al_dia(None, "5:x", "5:x")              # nunca terminó
    assert not corrida.al_dia(datetime(2025, 12, 1), "5:x", "5:x")  # bajo otra ventana
    assert not corrida.al_dia(datetime(2026, 2, 1), "5:x", "6:y")   # la fuente cambió
    assert not corrida.al_dia(datetime(2026, 2, 1), "5:x", None)    # la fuente no informa


def test_un_plazo_vencido_corta_la_corrida():
    corrida = base.Corrida(session=None, log=None, ventana=VENTANA,
                           ventana_cambiada=datetime(2026, 1, 1), plazo=datetime(2000, 1, 1))
    assert corrida.vencido()
    with pytest.raises(base.PlazoVencido):
        corrida.controlar_plazo()
