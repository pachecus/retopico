"""`lib/topic_evolution`: las ventanas de una serie, el parecido entre tópicos, los
vínculos, eventos y corrientes, los diagnósticos y el reporte.

Librería pura: las ventanas se arman a mano, con temas que no comparten palabras
ni mensajes, así que se sabe de antemano qué tiene que vincularse con qué.
"""

import json
from datetime import date

import numpy as np
import pytest

from lib.topic_evolution import (
    TopicoVentana, Ventana, acuerdo_con_mensajes, analizar, comparar_modos, comparar_sin_superposicion,
    generar_ventanas, geometria, matriz_score, por_mensajes, por_palabras, salto_sin_superposicion,
)
from lib.topic_evolution import diagnosticos, lectura, reporte
from lib.topic_evolution.similitud import mensajes_compartidos, por_centroides
from lib.topic_evolution.ventanas import dias_entre
from lib.topic_evolution.vinculos import Vinculo, mejores_pares_mutuos

FUTBOL = {"gol": 0.5, "partido": 0.3, "cuadro": 0.2}
CLIMA = {"lluvia": 0.5, "frío": 0.3, "viento": 0.2}
COMIDA = {"asado": 0.5, "mate": 0.3, "torta": 0.2}


def topico(id_dt, palabras, mensajes=(), **extra):
    return TopicoVentana(id_dt=id_dt, nombre=", ".join(palabras), palabras=dict(palabras),
                         mensajes=frozenset(mensajes), **extra)


def ventana(id_r, *topicos, desde=None, hasta=None, **meta):
    return Ventana(id_r=id_r, etiqueta=f"v{id_r}", topicos=list(topicos),
                   meta={"desde": desde, "hasta": hasta, **meta})


# ── Ventanas ─────────────────────────────────────────────────────────────────

def test_las_ventanas_avanzan_de_a_largo_menos_superposicion():
    ventanas = generar_ventanas(date(2019, 3, 1), date(2019, 3, 12), largo=6, superposicion=3)
    assert ventanas == [(date(2019, 3, 1), date(2019, 3, 6)), (date(2019, 3, 4), date(2019, 3, 9)),
                        (date(2019, 3, 7), date(2019, 3, 12))]


def test_sin_superposicion_las_ventanas_son_contiguas():
    ventanas = generar_ventanas(date(2019, 3, 1), date(2019, 3, 14), largo=7, superposicion=0)
    assert ventanas == [(date(2019, 3, 1), date(2019, 3, 7)), (date(2019, 3, 8), date(2019, 3, 14))]


def test_la_ultima_ventana_incompleta_se_descarta():
    # Un día más no alcanza para otra ventana de 6: siguen siendo tres.
    assert len(generar_ventanas(date(2019, 3, 1), date(2019, 3, 13), 6, 3)) == 3
    assert len(generar_ventanas(date(2019, 3, 1), date(2019, 3, 15), 6, 3)) == 4


def test_una_sola_ventana_si_el_periodo_es_justo_el_largo():
    assert generar_ventanas(date(2019, 3, 1), date(2019, 3, 6), 6, 3) == [(date(2019, 3, 1), date(2019, 3, 6))]


@pytest.mark.parametrize("largo, superposicion, fin, motivo", [
    (0, 0, date(2019, 3, 10), "al menos 1 día"),
    (6, 6, date(2019, 3, 10), "entre 0 y 5 días"),
    (6, -1, date(2019, 3, 10), "entre 0 y 5 días"),
    (6, 3, date(2019, 2, 28), "anterior a la de inicio"),
    (6, 3, date(2019, 3, 5), "no entra ni una ventana de 6"),
])
def test_unas_ventanas_mal_pedidas_se_rechazan(largo, superposicion, fin, motivo):
    with pytest.raises(ValueError, match=motivo):
        generar_ventanas(date(2019, 3, 1), fin, largo, superposicion)


@pytest.mark.parametrize("largo, paso, cada", [(6, 3, 2), (6, 6, 1), (6, 4, 2), (6, 7, 1), (7, 2, 4)])
def test_cada_cuantas_ventanas_dejan_de_pisarse(largo, paso, cada):
    assert salto_sin_superposicion(largo, paso) == cada


def _serie(*rangos):
    return [ventana(i, desde=d, hasta=h) for i, (d, h) in enumerate(rangos)]


def test_la_geometria_sale_de_las_fechas():
    geo = geometria(_serie(("2019-03-01", "2019-03-06"), ("2019-03-04", "2019-03-09"), ("2019-03-07", "2019-03-12")))
    assert (geo.largo, geo.paso, geo.regular, geo.superposicion, geo.salto) == (6, 3, True, 3, 2)


def test_una_serie_irregular_informa_el_largo_mayor_y_el_paso_menor():
    geo = geometria(_serie(("2019-03-01", "2019-03-06"), ("2019-03-04", "2019-03-12"), ("2019-03-10", "2019-03-15")))
    assert (geo.largo, geo.paso, geo.regular) == (9, 3, False)


@pytest.mark.parametrize("rangos", [
    [("2019-03-01", "2019-03-06")],                                     # una sola
    [("2019-03-01", "2019-03-06"), (None, "2019-03-09")],               # falta una fecha
    [("2019-03-01", "2019-03-06"), ("no es fecha", "2019-03-09")],
    [("2019-03-01", "2019-03-06"), ("2019-03-01", "2019-03-06")],       # empiezan el mismo día
])
def test_sin_fechas_o_sin_avance_no_hay_geometria(rangos):
    assert geometria(_serie(*rangos)) is None


def test_los_dias_de_una_ventana_a_otra_cuentan_las_dos_puntas():
    serie = _serie(("2019-03-01", "2019-03-06"), ("2019-03-04", "2019-03-09"))
    assert dias_entre(serie, 0, 1) == 9 and dias_entre(serie, 0, 0) == 6
    assert dias_entre([ventana(1), ventana(2)], 0, 1) is None


# ── Parecido por palabras ────────────────────────────────────────────────────

def test_por_palabras_da_uno_al_mismo_tema_y_cero_al_que_no_comparte_nada():
    a = ventana(1, topico(1, FUTBOL), topico(2, CLIMA))
    b = ventana(2, topico(3, CLIMA), topico(4, FUTBOL))
    assert por_palabras(a, b) == pytest.approx(np.array([[0.0, 1.0], [1.0, 0.0]]))


def test_por_palabras_no_vincula_el_grupo_sin_topico_ni_los_sin_contenido():
    a = ventana(1, topico(1, FUTBOL), topico(2, FUTBOL, es_outlier=True), topico(3, FUTBOL, sin_contenido=True))
    b = ventana(2, topico(4, FUTBOL))
    assert por_palabras(a, b).ravel().tolist() == pytest.approx([1.0, 0.0, 0.0])


def test_centrar_descuenta_lo_que_comparten_todos_los_topicos():
    comun = {"que": 0.6}
    a = ventana(1, topico(1, {**comun, "gol": 0.4}), topico(2, {**comun, "lluvia": 0.4}), topico(3, {**comun, "asado": 0.4}))
    sin_centrar = por_palabras(a, a, centrar=False)
    centrada = por_palabras(a, a)
    # Sin centrar, la palabra común hace que todos se parezcan; centrada, queda lo propio.
    assert sin_centrar[0, 1] == pytest.approx(0.36 / 0.52)
    assert centrada == pytest.approx(np.eye(3))


def test_con_menos_de_tres_temas_no_se_centra():
    comun = {"que": 0.6}
    a = ventana(1, topico(1, {**comun, "gol": 0.4}), topico(2, {**comun, "lluvia": 0.4}))
    assert por_palabras(a, a) == pytest.approx(por_palabras(a, a, centrar=False))


def test_un_topico_sin_palabras_no_se_parece_a_nada():
    a = ventana(1, topico(1, {}), topico(2, FUTBOL))
    assert por_palabras(a, a)[0].tolist() == [0.0, 0.0]


# ── Parecido por mensajes y por centroides ───────────────────────────────────

def test_por_mensajes_es_el_coseno_entre_los_conjuntos():
    a = ventana(1, topico(1, FUTBOL, {1, 2, 3, 4}), topico(2, CLIMA, {5, 6}))
    b = ventana(2, topico(3, FUTBOL, {1, 2}), topico(4, CLIMA, {3, 4, 5, 6}))
    esperado = np.array([[2 / np.sqrt(4 * 2), 2 / np.sqrt(4 * 4)], [0.0, 2 / np.sqrt(2 * 4)]])
    assert por_mensajes(a, b) == pytest.approx(esperado)
    assert mensajes_compartidos(a, b) == 6


def test_por_mensajes_cuenta_solo_los_que_estan_en_las_dos_ventanas():
    # Ventanas superpuestas a medias: el mismo tema, con la mitad de los mensajes en común.
    a = ventana(1, topico(1, FUTBOL, {1, 2, 3, 4}))
    b = ventana(2, topico(2, FUTBOL, {3, 4, 5, 6}))
    assert por_mensajes(a, b) == pytest.approx(np.array([[1.0]]))
    assert mensajes_compartidos(a, b) == 2


def test_por_mensajes_no_cuenta_los_que_cayeron_sin_topico():
    a = ventana(1, topico(1, FUTBOL, {1, 2, 3, 4}))
    b = ventana(2, topico(2, FUTBOL, {1, 2}), topico(3, {}, {3, 4}, es_outlier=True))
    # Los 4 están en las dos ventanas, pero sólo 2 en un tema de `b`.
    assert por_mensajes(a, b)[0].tolist() == pytest.approx([2 / np.sqrt(4 * 2), 0.0])


def test_sin_mensajes_en_comun_por_mensajes_da_cero():
    a = ventana(1, topico(1, FUTBOL, {1, 2}))
    b = ventana(2, topico(2, FUTBOL, {3, 4}))
    assert por_mensajes(a, b).tolist() == [[0.0]] and mensajes_compartidos(a, b) == 0
    assert mensajes_compartidos(ventana(1), ventana(2)) == 0


def test_por_centroides_es_el_coseno_y_no_baja_de_cero():
    a = ventana(1, topico(1, FUTBOL, centroide=np.array([1.0, 0.0])), topico(2, CLIMA, centroide=np.array([0.0, 2.0])),
                topico(3, COMIDA))
    b = ventana(2, topico(4, FUTBOL, centroide=np.array([3.0, 0.0])), topico(5, CLIMA, centroide=np.array([-1.0, 0.0])))
    assert por_centroides(a, b) == pytest.approx(np.array([[1.0, 0.0], [0.0, 0.0], [0.0, 0.0]]))


def test_centroides_de_distinta_dimension_se_rechazan():
    a = ventana(1, topico(1, FUTBOL, centroide=np.ones(2)))
    b = ventana(2, topico(2, FUTBOL, centroide=np.ones(3)))
    with pytest.raises(ValueError, match="distinta dimensión"):
        por_centroides(a, b)


# ── La medida combinada ──────────────────────────────────────────────────────

def test_un_metodo_que_no_existe_se_rechaza():
    with pytest.raises(ValueError, match="metodo debe ser uno de"):
        matriz_score(ventana(1, topico(1, FUTBOL)), ventana(2, topico(2, FUTBOL)), "telepatia")


def test_pedir_una_medida_sin_su_dato_se_rechaza():
    a, b = ventana(1, topico(1, FUTBOL, {1})), ventana(2, topico(2, FUTBOL, {2}))
    with pytest.raises(ValueError, match="no comparten mensajes"):
        matriz_score(a, b, "mensajes")
    with pytest.raises(ValueError, match="Falta calcular los centroides"):
        matriz_score(a, b, "centroide")


def test_el_combinado_usa_solo_las_medidas_con_senal():
    a = ventana(1, topico(1, FUTBOL, range(40)))
    pocos = ventana(2, topico(2, FUTBOL, range(29)))                # 29 en común: no alcanza
    muchos = ventana(3, topico(3, FUTBOL, range(30)))
    assert matriz_score(a, pocos, "combinado")[1] == ["palabras"]
    assert matriz_score(a, muchos, "combinado")[1] == ["palabras", "mensajes"]
    # Pidiendo sólo mensajes alcanza con uno en común.
    assert matriz_score(a, pocos, "mensajes")[1] == ["mensajes"]


def test_el_combinado_promedia_con_los_pesos():
    a = ventana(1, topico(1, FUTBOL, range(40)))
    b = ventana(2, topico(2, CLIMA, range(40)))                     # mismos mensajes, otras palabras
    assert matriz_score(a, b, "combinado")[0] == pytest.approx(np.array([[0.5]]))
    assert matriz_score(a, b, "combinado", pesos={"mensajes": 3.0})[0] == pytest.approx(np.array([[0.75]]))


# ── Vínculos, eventos y corrientes ───────────────────────────────────────────

def _serie_simple():
    """El fútbol sigue, el clima muere y la comida nace."""
    return [
        ventana(10, topico(1, FUTBOL, {1, 2, 3}), topico(2, CLIMA, {4, 5}), desde="2019-03-01", hasta="2019-03-07"),
        ventana(11, topico(3, FUTBOL, {6, 7}), topico(4, COMIDA, {8}), desde="2019-03-08", hasta="2019-03-14"),
    ]


def test_un_tema_que_sigue_se_vincula_y_los_demas_mueren_o_nacen():
    analisis = analizar(_serie_simple())
    assert [(v.desde, v.hasta, round(v.score, 6), v.salto) for v in analisis.vinculos] == [((0, 0), (1, 0), 1.0, 0)]
    assert sorted((e.tipo, e.ventana, e.topico) for e in analisis.eventos) == [
        ("muere", 0, 1), ("nace", 1, 1)]
    assert analisis.medidas == [["palabras"]] and analisis.acuerdos == [] and analisis.advertencias == []


def test_las_corrientes_van_de_la_mas_larga_a_la_mas_corta_con_sus_mensajes():
    corrientes = analizar(_serie_simple()).corrientes
    assert [(c.id, c.miembros, c.largo, c.unicos, c.mensajes) for c in corrientes] == [
        (1, [(0, 0), (1, 0)], 2, 5, {0: 3, 1: 2}),
        (2, [(0, 1)], 1, 2, {0: 2}),
        (3, [(1, 1)], 1, 1, {1: 1}),
    ]
    # Lleva el nombre de su tópico con más mensajes.
    assert corrientes[0].nombre == "gol, partido, cuadro" and corrientes[0].huecos == 0


def test_el_resumen_de_la_serie():
    analisis = analizar(_serie_simple())
    resumen = analisis.resumen()
    assert {k: resumen[k] for k in (
        "ventanas", "topicos", "vinculos", "vinculos_con_salto", "corrientes", "corrientes_de_2_o_mas",
        "largo_maximo", "mensajes_con_tema", "mensajes_en_corrientes_persistentes", "tasa_nace", "tasa_muere",
        "dias_maximo", "advertencias")} == {
        "ventanas": 2, "topicos": 4, "vinculos": 1, "vinculos_con_salto": 0, "corrientes": 3,
        "corrientes_de_2_o_mas": 1, "largo_maximo": 2, "mensajes_con_tema": 8,
        "mensajes_en_corrientes_persistentes": 5, "tasa_nace": 0.5, "tasa_muere": 0.5, "dias_maximo": 14,
        "advertencias": 0}
    assert resumen["eventos"] == {"nace": 1, "muere": 1, "continua": 0, "se_divide": 0, "se_fusiona": 0}
    assert resumen["proporcion_en_corrientes_persistentes"] == 0.625
    assert analisis.dias(analisis.corrientes[0]) == 14


def test_el_analisis_se_puede_guardar_como_json():
    datos = analizar(_serie_simple()).a_dict()
    json.dumps(datos, allow_nan=False)
    assert datos["vinculos"] == [{"desde": [0, 0], "hasta": [1, 0], "score": 1.0, "salto": 0}]
    assert datos["corrientes"][0]["mensajes"] == {"0": 3, "1": 2}
    assert [t["id_dt"] for t in datos["ventanas"][0]["topicos"]] == [1, 2]


def test_con_ventanas_superpuestas_cada_mensaje_se_cuenta_una_vez():
    serie = [ventana(1, topico(1, FUTBOL, {1, 2, 3, 4})), ventana(2, topico(2, FUTBOL, {3, 4, 5}))]
    corriente = analizar(serie).corrientes[0]
    assert corriente.mensajes == {0: 4, 1: 3} and corriente.unicos == 5


def test_un_tema_que_falta_una_ventana_se_vincula_con_salto():
    serie = [ventana(1, topico(1, FUTBOL, {1})), ventana(2, topico(2, CLIMA, {2})), ventana(3, topico(3, FUTBOL, {3}))]
    con_salto = analizar(serie, salto_max=1)
    assert [(v.desde, v.hasta, v.salto) for v in con_salto.vinculos] == [((0, 0), (2, 0), 1)]
    assert con_salto.corrientes[0].huecos == 1 and con_salto.resumen()["vinculos_con_salto"] == 1
    # Sin salto permitido, muere y renace.
    sin_salto = analizar(serie, salto_max=0)
    assert sin_salto.vinculos == []
    assert {(e.tipo, e.ventana) for e in sin_salto.eventos} == {("muere", 0), ("nace", 1), ("muere", 1), ("nace", 2)}


def test_el_salto_no_vincula_lo_que_ya_tiene_par():
    # El fútbol está en las tres: el vínculo 0→2 no se agrega, ya siguió por la del medio.
    serie = [ventana(i, topico(i, FUTBOL, {i})) for i in (1, 2, 3)]
    assert [(v.desde, v.hasta) for v in analizar(serie, salto_max=1).vinculos] == [((0, 0), (1, 0)), ((1, 0), (2, 0))]


def test_un_tema_que_se_abre_en_dos_se_divide_y_dos_que_se_juntan_se_fusionan():
    ambos = topico(1, {"gol": 0.5, "lluvia": 0.5}, {1, 2})
    futbol, clima = topico(2, {"gol": 1.0}, {3}), topico(3, {"lluvia": 1.0}, {4})
    division = analizar([ventana(1, ambos), ventana(2, futbol, clima)])
    assert [(e.tipo, e.ventana, e.topico, e.con) for e in division.eventos if e.tipo == "se_divide"] == [
        ("se_divide", 0, 0, ((1, 0), (1, 1)))]
    assert len(division.corrientes) == 1 and division.corrientes[0].miembros == [(0, 0), (1, 0), (1, 1)]

    fusion = analizar([ventana(1, futbol, clima), ventana(2, ambos)])
    assert [(e.tipo, e.ventana, e.topico, e.con) for e in fusion.eventos if e.tipo == "se_fusiona"] == [
        ("se_fusiona", 1, 0, ((0, 0), (0, 1)))]


def test_con_los_mejores_pares_mutuos_no_hay_divisiones():
    ambos = topico(1, {"gol": 0.6, "lluvia": 0.4}, {1, 2})
    serie = [ventana(1, ambos), ventana(2, topico(2, {"gol": 1.0}, {3}), topico(3, {"lluvia": 1.0}, {4}))]
    mutuas = analizar(serie, modo_corrientes="mutuas")
    # Los dos vínculos se encuentran igual; sólo el mejor arma la corriente.
    assert len(mutuas.vinculos) == 2
    assert [(v.desde, v.hasta) for v in mutuas.vinculos_usados] == [((0, 0), (1, 0))]
    assert not [e for e in mutuas.eventos if e.tipo == "se_divide"]
    assert [c.miembros for c in mutuas.corrientes] == [[(0, 0), (1, 0)], [(1, 1)]]

    modos = comparar_modos(mutuas)
    assert set(modos) == {"conectadas", "mutuas"}
    assert (modos["conectadas"]["vinculos"], modos["conectadas"]["se_divide"]) == (2, 1)
    assert (modos["mutuas"]["vinculos"], modos["mutuas"]["se_divide"]) == (1, 0)
    assert modos["conectadas"]["max_topicos_por_ventana"] == 2 and modos["mutuas"]["max_topicos_por_ventana"] == 1


def test_los_mejores_pares_mutuos_dejan_un_vinculo_por_topico_en_cada_sentido():
    vinculos = [Vinculo((0, 0), (1, 0), 0.9), Vinculo((0, 0), (1, 1), 0.5), Vinculo((0, 1), (1, 0), 0.4),
                Vinculo((0, 1), (1, 1), 0.6)]
    assert mejores_pares_mutuos(vinculos) == [vinculos[0], vinculos[3]]


def test_el_umbral_decide_que_se_vincula():
    serie = [ventana(1, topico(1, {"gol": 0.5, "lluvia": 0.5}, {1})), ventana(2, topico(2, {"gol": 1.0}, {2}))]
    assert len(analizar(serie, umbral=0.70).vinculos) == 1          # el coseno es 0,707
    assert len(analizar(serie, umbral=0.71).vinculos) == 0


@pytest.mark.parametrize("parametros, motivo", [
    ({"umbral": 0.0}, "umbral tiene que estar entre 0 y 1"),
    ({"umbral": 1.5}, "umbral tiene que estar entre 0 y 1"),
    ({"modo_corrientes": "todas"}, "modo_corrientes tiene que ser uno de"),
    ({"metodo": "telepatia"}, "metodo debe ser uno de"),
])
def test_un_analisis_mal_pedido_se_rechaza(parametros, motivo):
    with pytest.raises(ValueError, match=motivo):
        analizar(_serie_simple(), **parametros)


def test_con_una_sola_ventana_no_hay_que_seguir():
    with pytest.raises(ValueError, match="al menos dos ventanas"):
        analizar(_serie_simple()[:1])


def test_las_ventanas_que_comparten_mensajes_miden_el_acuerdo_de_las_palabras():
    a = ventana(1, topico(1, FUTBOL, range(0, 20)), topico(2, CLIMA, range(20, 40)))
    b = ventana(2, topico(3, CLIMA, range(20, 40)), topico(4, FUTBOL, range(0, 20)))
    analisis = analizar([a, b])
    assert analisis.acuerdos == [{
        "desde": 0, "hasta": 1, "medida": "palabras", "mensajes_compartidos": 40, "topicos_de_a": 2,
        "topicos_de_b": 2, "evaluados": 2, "aciertos_1": 2, "aciertos_3": 2, "tasa_1": 1.0, "tasa_3": 1.0}]


def test_el_acuerdo_no_se_puede_medir_sin_mensajes_en_comun():
    with pytest.raises(ValueError, match="no comparten mensajes"):
        acuerdo_con_mensajes(*_serie_simple())


def test_el_acuerdo_no_evalua_un_topico_que_se_reparte():
    a = ventana(1, topico(1, FUTBOL, range(0, 40)))
    b = ventana(2, *(topico(10 + i, FUTBOL, range(i * 8, i * 8 + 8)) for i in range(5)))
    # Cada parte se lleva un quinto: 8 / raíz(40 · 8) = 0,447, y ningún par llega a 0,5.
    acuerdo = acuerdo_con_mensajes(a, b)
    assert acuerdo["evaluados"] == 0 and acuerdo["tasa_1"] is None


# ── Sin superposición ────────────────────────────────────────────────────────

def test_una_serie_que_no_se_pisa_no_tiene_con_que_compararse():
    assert comparar_sin_superposicion(analizar(_serie_simple())) is None
    assert comparar_sin_superposicion(analizar([ventana(1, topico(1, FUTBOL)), ventana(2, topico(2, FUTBOL))])) is None


def test_una_serie_superpuesta_se_compara_con_sus_subseries():
    rangos = [("2019-03-01", "2019-03-06"), ("2019-03-04", "2019-03-09"), ("2019-03-07", "2019-03-12"),
              ("2019-03-10", "2019-03-15")]
    serie = [ventana(i, topico(i, FUTBOL, {i}), desde=d, hasta=h) for i, (d, h) in enumerate(rangos)]
    comparacion = comparar_sin_superposicion(analizar(serie))
    assert comparacion["geometria"] == {"largo": 6, "paso": 3, "superposicion": 3, "regular": True, "cada": 2}
    assert [s["ventanas"] for s in comparacion["subseries"]] == [[0, 2], [1, 3]]
    assert comparacion["completa"]["ventanas"] == 4 and comparacion["promedio"]["ventanas"] == 2
    # Las duraciones van en días: de la primera ventana a la última.
    assert comparacion["completa"]["dias_maximo"] == 15
    assert [s["resumen"]["dias_maximo"] for s in comparacion["subseries"]] == [12, 12]


def test_por_mensajes_no_hay_comparacion_sin_superposicion():
    rangos = [("2019-03-01", "2019-03-06"), ("2019-03-04", "2019-03-09")]
    serie = [ventana(i, topico(i, FUTBOL, {1, 2}), desde=d, hasta=h) for i, (d, h) in enumerate(rangos)]
    assert comparar_sin_superposicion(analizar(serie, metodo="mensajes")) is None


# ── Diagnósticos ─────────────────────────────────────────────────────────────

STOPWORDS = {"que", "de", "la"}


def test_un_topico_de_puro_stopword_queda_sin_contenido_y_no_se_vincula():
    ruido = {"que": 0.5, "de": 0.3, "gol": 0.2}
    serie = [ventana(1, topico(1, ruido, {1}), topico(2, FUTBOL, {2})),
             ventana(2, topico(3, ruido, {3}), topico(4, FUTBOL, {4}))]
    assert diagnosticos.proporcion_de_stopwords(serie[0].topicos[0], STOPWORDS) == pytest.approx(0.8)
    analisis = analizar(serie, stopwords=STOPWORDS)
    assert [t.sin_contenido for v in serie for t in v.topicos] == [True, False, True, False]
    assert [(v.desde, v.hasta) for v in analisis.vinculos] == [((0, 1), (1, 1))]
    assert analisis.resumen()["sin_topico_por_ventana"][0] == {
        "ventana": 0, "mensajes": 0, "proporcion": 0.0, "mensajes_sin_contenido": 1, "topicos_sin_contenido": 1}


def test_marcar_sin_contenido_respeta_el_maximo_y_saltea_lo_que_no_es_tema():
    v = ventana(1, topico(1, {"que": 0.7, "gol": 0.3}), topico(2, {"que": 0.69, "gol": 0.31}),
                topico(3, {"que": 1.0}, es_outlier=True), topico(4, {}))
    assert diagnosticos.marcar_sin_contenido(v, STOPWORDS) == 1
    assert [t.sin_contenido for t in v.topicos] == [True, False, False, False]
    assert diagnosticos.marcar_sin_contenido(v, STOPWORDS, maximo=0.5) == 2


def test_una_ventana_sin_ningun_tema_se_avisa():
    serie = [ventana(1, topico(1, {"que": 1.0}, {1})), ventana(2, topico(2, FUTBOL, {2}))]
    analisis = analizar(serie, stopwords=STOPWORDS)
    assert analisis.advertencias == ["Ventana 0 (run 1, v1): ningún tópico tiene contenido (1 son casi puro stopword)."]
    assert analisis.vinculos == []


def test_una_ventana_con_temas_que_se_confunden_se_avisa():
    # Dos pares de tópicos iguales entre sí: 4 de los 12 pares ordenados pasan el umbral.
    v = ventana(1, topico(1, FUTBOL), topico(2, FUTBOL), topico(3, CLIMA), topico(4, CLIMA))
    d = diagnosticos.distinguibilidad(v, umbral=0.3)
    assert d == {"temas": 4, "media": 0.333, "proporcion": 0.333, "confusa": True}
    avisos = diagnosticos.advertencias([v, ventana(2, topico(9, FUTBOL))], 0.3)
    assert len(avisos) == 1 and "se parecen demasiado entre sí por palabras" in avisos[0]
    # Si no se vincula por palabras, no hay de qué avisar.
    assert diagnosticos.advertencias([v], 0.3, por_palabras_en_uso=False) == []


def test_lo_que_comparten_todos_los_temas_no_los_vuelve_confusos():
    # Al centrar se descuenta lo común a toda la ventana: queda lo propio de cada uno.
    v = ventana(1, *(topico(i, {"gol": 0.5, "partido": 0.4, f"propia{i}": 0.1}) for i in range(3)))
    assert diagnosticos.distinguibilidad(v, 0.3)["confusa"] is False


def test_con_menos_de_tres_temas_una_ventana_no_es_confusa():
    v = ventana(1, topico(1, FUTBOL), topico(2, FUTBOL))
    assert diagnosticos.distinguibilidad(v, 0.3) == {"temas": 2, "media": 0.0, "proporcion": 0.0, "confusa": False}


def test_tres_temas_distintos_no_son_confusos():
    v = ventana(1, topico(1, FUTBOL), topico(2, CLIMA), topico(3, COMIDA))
    assert diagnosticos.distinguibilidad(v, 0.3) == {"temas": 3, "media": 0.0, "proporcion": 0.0, "confusa": False}


# ── Lectura ──────────────────────────────────────────────────────────────────

def test_las_palabras_de_un_topico_salen_normalizadas_y_en_minusculas():
    assert lectura.palabras_de("x", [["Gol", 3], ["partido", 1]]) == {"gol": 0.75, "partido": 0.25}


def test_una_palabra_repetida_se_queda_con_el_peso_mayor():
    assert lectura.palabras_de("x", [["gol", 1], ["GOL", 3]]) == {"gol": 1.0}


def test_sin_keywords_las_palabras_salen_del_nombre_por_su_lugar():
    palabras = lectura.palabras_de("gol, partido, cuad...", None)
    # La última, cortada por el largo del nombre, se descarta. El peso es el inverso del lugar.
    assert palabras == pytest.approx({"gol": 2 / 3, "partido": 1 / 3})


@pytest.mark.parametrize("keywords", [
    [["gol", 0.5], ["partido", None]], [["gol", 0.5], ["partido", "mucho"]], [["gol", 0.5], ["partido", 0]],
    [["gol", 0.5], ["partido", True]], [["gol", 0.5], ["partido"]],
])
def test_un_peso_que_no_sirve_hace_usar_los_lugares_para_todas(keywords):
    assert lectura.palabras_de("x", keywords) == pytest.approx({"gol": 2 / 3, "partido": 1 / 3})


@pytest.mark.parametrize("nombre, keywords", [(None, None), ("", []), ("x", [["  ", 1]])])
def test_un_topico_sin_palabras_queda_vacio(nombre, keywords):
    esperado = {} if nombre != "x" else {"x": 1.0}
    assert lectura.palabras_de(nombre, keywords) == esperado


def test_los_centroides_promedian_los_embeddings_de_los_mensajes():
    v = ventana(1, topico(1, FUTBOL, {10, 11}), topico(2, CLIMA, {12}), topico(3, COMIDA, {99}),
                topico(4, {}, {10}, es_outlier=True))
    lectura.con_centroides(v, np.array([10, 11, 12]), np.array([[1.0, 0.0], [0.0, 1.0], [4.0, 4.0]]))
    assert v.topicos[0].centroide.tolist() == [0.5, 0.5] and v.topicos[1].centroide.tolist() == [4.0, 4.0]
    # Sin ningún mensaje con embedding, o si no es un tema: sin centroide.
    assert v.topicos[2].centroide is None and v.topicos[3].centroide is None


def test_una_lista_de_stopwords_que_falta_no_corta_nada():
    palabras, faltantes = lectura.cargar_stopwords(["no_existe.txt"])
    assert palabras == set() and faltantes == ["no_existe.txt"]


def test_la_carpeta_de_embeddings_de_un_run(tmp_path):
    assert lectura.directorio_de_embeddings(tmp_path, 7) == tmp_path / "embeddings" / "run_7"


# ── Reporte ──────────────────────────────────────────────────────────────────

def test_las_palabras_utiles_saltean_las_stopwords_salvo_que_no_quede_otra():
    t = topico(1, {"que": 0.5, "gol": 0.3, "partido": 0.2})
    assert reporte.palabras_utiles(t, STOPWORDS, 2) == ["gol", "partido"]
    assert reporte.palabras_utiles(topico(2, {"que": 0.6, "de": 0.4}), STOPWORDS, 2) == ["que", "de"]


def test_la_etiqueta_de_un_topico():
    assert reporte.etiqueta_de(topico(1, {"gol": 0.4, "partido": 0.3, "cuadro": 0.2, "técnico": 0.1}), ()) == "gol · partido · cuadro"
    assert reporte.etiqueta_de(topico(2, FUTBOL, es_outlier=True), ()) == "Sin tópico"
    assert reporte.etiqueta_de(TopicoVentana(id_dt=3, nombre="Un nombre"), ()) == "Un nombre"
    assert reporte.etiqueta_de(TopicoVentana(id_dt=4), ()) == "tópico 4"


def test_una_serie_pareja_no_tiene_avisos():
    assert reporte.avisos_de_serie(_serie_simple()) == []


def test_los_avisos_de_una_serie_que_mezcla_cosas():
    serie = [
        ventana(1, topico(1, FUTBOL, range(10)), desde="2019-03-01", hasta="2019-03-06", id_mdl=1, params_mi={"k": 5}),
        ventana(2, topico(2, FUTBOL, range(30)), desde="2019-03-10", hasta="2019-03-18", id_mdl=1, params_mi={"k": 9}),
        ventana(3, topico(3, FUTBOL, range(10)), desde="2019-03-20", hasta="2019-03-25", id_mdl=1, params_mi={"k": 5}),
    ]
    avisos = reporte.avisos_de_serie(serie)
    assert len(avisos) == 3
    assert "vienen de 2 configuraciones distintas" in avisos[0]
    assert "no tienen todas el mismo largo" in avisos[1]
    assert "tamaños muy distintos (de 10 a 30 mensajes)" in avisos[2]
    # Los días sin cubrir no se avisan acá: en una serie irregular se comparan el largo
    # mayor (9) y el paso menor (9), y con esos no queda ningún hueco.


def test_los_dias_que_ninguna_ventana_cubre_se_avisan():
    serie = [ventana(i, topico(i, FUTBOL, range(10)), desde=d, hasta=h)
             for i, (d, h) in enumerate([("2019-03-01", "2019-03-06"), ("2019-03-10", "2019-03-15")])]
    avisos = reporte.avisos_de_serie(serie)
    assert len(avisos) == 1 and "quedan 3 día(s) sin cubrir" in avisos[0]


def test_los_avisos_de_una_serie_sin_fechas_o_que_no_avanza():
    assert reporte.avisos_de_serie([ventana(1), ventana(2)]) == [
        "Alguna ventana no tiene fechas en el run: el orden es el que se eligió, no el cronológico."]
    mismo_dia = [ventana(i, desde="2019-03-01", hasta="2019-03-06") for i in (1, 2)]
    assert reporte.avisos_de_serie(mismo_dia) == ["Hay ventanas que empiezan el mismo día: no forman una serie."]


def _fuente(id_dt, red, foro, mensajes):
    return {"id_sm": 1, "source": red, "id_f": 1, "forum": foro, "id_dt": id_dt, "messages": mensajes}


def test_el_reporte_arma_las_corrientes_con_su_volumen_y_sus_fuentes():
    analisis = analizar(_serie_simple())
    fuentes = {10: [_fuente(1, "Reddit", "r/uruguay", 2), _fuente(1, "YouTube", "canal", 1),
                    _fuente(2, "Reddit", "r/uruguay", 2)],
               11: [_fuente(3, "Reddit", "r/uruguay", 2), _fuente(4, "YouTube", "canal", 1)]}
    datos = reporte.construir_reporte(analisis, fuentes, ["un aviso"])
    json.dumps(datos, allow_nan=False)

    assert set(datos) == {
        "config", "comparacion_modos", "geometria", "advertencias", "resumen", "medidas_por_par", "acuerdos",
        "comparacion", "ventanas", "corrientes", "corrientes_persistentes", "vinculos", "eventos", "totales"}
    assert datos["config"] == {"metodo": "palabras", "umbral": 0.3, "modo_corrientes": "conectadas"}
    assert datos["geometria"] == {"largo": 7, "paso": 7, "superposicion": 0, "regular": True}
    assert datos["advertencias"] == ["un aviso"] and datos["comparacion"] is None

    # Sólo las corrientes de dos ventanas o más: el clima y la comida van en los eventos.
    assert datos["corrientes_persistentes"] == 1
    assert datos["corrientes"] == [{
        "id": 1, "etiqueta": "gol · partido · cuadro", "largo": 2, "huecos": 0, "dias": 14, "unicos": 5,
        "primera": 0, "ultima": 1, "mensajes": [3, 2],
        "palabras": {"0": ["gol", "partido", "cuadro"], "1": ["gol", "partido", "cuadro"]},
        "topicos": {"0": [{"etiqueta": "gol · partido · cuadro", "mensajes": 3, "id_dt": 1}],
                    "1": [{"etiqueta": "gol · partido · cuadro", "mensajes": 2, "id_dt": 3}]},
        "redes": {"Reddit": [2, 2], "YouTube": [1, 0]},
        "foros": {"Reddit / r/uruguay": [2, 2], "YouTube / canal": [1, 0]},
    }]
    assert datos["eventos"] == [
        {"tipo": "muere", "ventana": 0, "etiqueta": "lluvia · frío · viento", "mensajes": 2, "con": []},
        {"tipo": "nace", "ventana": 1, "etiqueta": "asado · mate · torta", "mensajes": 1, "con": []},
    ]
    assert datos["vinculos"] == [{"desde": [0, 0], "hasta": [1, 0], "score": 1.0, "salto": 0}]
    # Los totales cuentan todos los tópicos, no sólo los de las corrientes.
    assert datos["totales"] == {"redes": {"Reddit": [4, 2], "YouTube": [1, 1]},
                                "foros": {"Reddit / r/uruguay": [4, 2], "YouTube / canal": [1, 1]}}
    assert [(v["ventana"], v["id_r"], v["desde"], v["total"]) for v in datos["ventanas"]] == [
        (0, 10, "2019-03-01", 5), (1, 11, "2019-03-08", 3)]


def test_el_reporte_sale_igual_sin_las_fuentes():
    datos = reporte.construir_reporte(analizar(_serie_simple()), {}, [])
    assert datos["corrientes"][0]["redes"] == {} and datos["totales"] == {"redes": {}, "foros": {}}


def test_un_evento_de_division_dice_en_que_se_abrio_y_con_que_parecido():
    serie = [ventana(1, topico(1, {"gol": 0.5, "lluvia": 0.5}, {1, 2})),
             ventana(2, topico(2, {"gol": 1.0}, {3}), topico(3, {"lluvia": 1.0}, {4}))]
    datos = reporte.construir_reporte(analizar(serie), {}, [])
    division = next(e for e in datos["eventos"] if e["tipo"] == "se_divide")
    assert division["con"] == [{"ventana": 1, "etiqueta": "gol", "mensajes": 1, "parecido": 0.7071},
                               {"ventana": 1, "etiqueta": "lluvia", "mensajes": 1, "parecido": 0.7071}]
    # Los que continúan no se listan como eventos.
    assert "continua" not in {e["tipo"] for e in datos["eventos"]}
