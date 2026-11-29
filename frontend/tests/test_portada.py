"""La portada (`app.py`): los cuatro números del corpus, la constelación de
tópicos de la última corrida evaluada y por dónde empezar.

Los números salen de la API de prueba; la corrida se simula, para que la
constelación no dependa de lo que dejaron los tests del backend.
"""

import re

import pytest

from conftest import leer, textos

pytestmark = pytest.mark.api

PAGINA = "app.py"
ID = 70


def _flow(per_topic, sources=None, words=None):
    """Las evaluaciones del run con su `source_flow`: `per_topic` es
    `{id_dt: (mensajes, {id_sm: mensajes})}`."""
    words = words or {}
    return [{"id_r": ID, "name_em": "source_flow", "status_ev": "FINISHED", "results_ev": {
        "global": {"messages": sum(n for n, _ in per_topic.values())},
        "per_topic": {id_dt: {"messages": n, "per_source": por_red, "words": words.get(id_dt, [f"p{id_dt}"])}
                      for id_dt, (n, por_red) in per_topic.items()},
        "detail": {"sources": sources or {"1": "Reddit", "2": "Youtube"}},
    }}]


@pytest.fixture
def portada(abrir, api):
    def armar(evaluaciones=None):
        if evaluaciones is not None:
            api.responder("GET", "/evaluations", [{"id_r": e["id_r"], "name_em": e["name_em"],
                                                   "status_ev": e["status_ev"]} for e in evaluaciones])
            api.responder("GET", f"/runs/{ID}/evaluations", evaluaciones)
            api.responder("GET", "/runs", [{"id_r": ID, "desc_r": "Corrida de prueba"}])
        return abrir(PAGINA)
    return armar


def _html(at):
    return "\n".join(str(m.value) for m in at.markdown)


def _burbujas(at):
    return re.findall(r'<circle r="([\d.]+)" fill="([^"]+)"', _html(at))


# ── Los números ──────────────────────────────────────────────────────────────

def test_los_numeros_son_los_del_corpus(portada):
    resumen = leer("/resumen")
    redes = len(leer("/social-media"))
    html = _html(portada(evaluaciones=_flow({"1": (10, {}), "2": (5, {})})))
    mensajes = f"{resumen['messages']:,}".replace(",", ".")
    # Lo que lee un lector de pantalla, y el valor al que llega el contador.
    assert f'aria-label="{mensajes} mensajes"' in html
    assert f'aria-label="{redes} redes"' in html and f'aria-label="{resumen["forum"]} foros"' in html
    assert 'aria-label="2 tópicos"' in html
    # Los mensajes en décimas de millón: el CSS los escribe como "1,1 M".
    assert f'class="rt-numero rt-millones" style="--fin:{round(resumen["messages"] / 100_000)}"' in html


def test_si_el_resumen_falla_lo_dice_y_sigue(portada, api):
    api.responder("GET", "/resumen", {"detail": "se rompió"}, 500)
    at = portada()
    assert any("No se pudieron leer los números del corpus" in e.value for e in at.error)
    assert ":orange[:material/explore:] Por dónde empezar" in [s.value for s in at.subheader]


# ── La constelación ──────────────────────────────────────────────────────────

def test_una_burbuja_por_topico_del_tamano_de_sus_mensajes(portada):
    at = portada(_flow({"1": (400, {"1": 300, "2": 100}), "2": (100, {"2": 100}), "3": (25, {})},
                       words={"1": ["fútbol", "peñarol"]}))
    radios = [float(r) for r, _ in _burbujas(at)]
    # Del más grande al más chico, con el área proporcional a los mensajes.
    assert radios == sorted(radios, reverse=True) and len(radios) == 3
    assert radios[0] == pytest.approx(2 * radios[1])
    # El color es el de la red con más mensajes; sin datos por red, el de tópico.
    from components.colores import TOPIC_COLOR, color_red
    assert [c for _, c in _burbujas(at)] == [color_red("Reddit"), color_red("Youtube"), TOPIC_COLOR]
    html = _html(at)
    assert "<title>T1 · fútbol, peñarol\n400 mensajes · 75 % en Reddit</title>" in html
    assert any("**Corrida de prueba** (#70)" in c.value for c in at.caption)
    assert "Ver esta corrida en Tópicos" in [p.value for p in at.get("page_link")]


def test_las_palabras_del_usuario_se_escapan(portada):
    at = portada(_flow({"1": (100, {"1": 100})}, words={"1": ["<script>", "a&b"]}))
    html = _html(at)
    assert "&lt;script&gt;" in html and "<script>" not in html


def test_la_leyenda_apaga_las_redes_que_no_dominan_ningun_topico(portada):
    html = _html(portada(_flow({"1": (100, {"1": 90, "2": 10})})))
    assert "Youtube · no domina ninguno" in html
    assert html.index("Reddit</span>") < html.index("Youtube · no domina")


def test_entran_a_lo_sumo_36_burbujas(portada):
    at = portada(_flow({str(i): (100 + i, {}) for i in range(1, 50)}))
    assert len(_burbujas(at)) == 36
    assert any(c.value.startswith("Los 36 tópicos con más mensajes") for c in at.caption)


def test_sin_corrida_evaluada_lo_explica(portada):
    at = portada(evaluaciones=[])
    assert any("Todavía no hay una corrida con la evaluación source_flow" in i.value for i in at.info)
    assert not _burbujas(at)


def test_si_los_topicos_no_cargan_lo_dice(portada, api):
    api.responder("GET", "/evaluations", {"detail": "se rompió"}, 500)
    assert any("No se pudieron leer los tópicos" in e.value for e in portada().error)


# ── Por dónde empezar ────────────────────────────────────────────────────────

def test_por_donde_empezar_lleva_a_cuatro_paginas(portada):
    at = portada(evaluaciones=[])
    assert [p.value for p in at.get("page_link") if p.value.startswith("Ir a ")] == [
        "Ir a Tópicos", "Ir a Tareas", "Ir a Mensajes", "Ir a Recolección"]
    assert "De qué se habla en las redes uruguayas" in textos(at)
