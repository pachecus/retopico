"""
Vínculos, eventos y corrientes
==============================
De las matrices de parecido entre ventanas consecutivas a la historia de cada
tema:

- **Vínculo**: «el tópico `a` de la ventana `t` es el tópico `b` de la ventana
  `t+1`», con su puntaje. Se vinculan los pares que pasan un umbral, sin forzar
  que sea uno a uno: así aparecen las divisiones y las fusiones.
- **Evento**: nace (sin predecesor), muere (sin sucesor), continúa, se divide (dos
  o más sucesores) o se fusiona (dos o más predecesores). Con `mutuas` no hay
  divisiones ni fusiones: salen solo de los mejores pares mutuos.
- **Corriente**: un grupo de tópicos conectados por vínculos, directamente o a través
  de otros, o solo por sus mejores pares mutuos (ver `MODOS_DE_CORRIENTES`).

Un tema que baja una semana y vuelve a la siguiente no muere y renace: con
`salto_max` se intenta vincular, entre ventanas separadas por hasta ese número de
ventanas, los tópicos que quedaron sin vincular. No se vinculan si, por palabras, los
dos tenían un par en una ventana del medio: ahí el tema no faltó, lo cortó el umbral.

Si las ventanas se superponen, un mismo mensaje cae en dos de ellas. Los volúmenes
de las corrientes y del resumen cuentan cada mensaje **una sola vez** (la unión de los
ids), así la superposición no los infla.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from statistics import mean, median
from typing import Any, Collection

import numpy as np

from .controles import acuerdo_con_mensajes
from .diagnosticos import RUIDO_MAX, advertencias, marcar_sin_contenido
from .similitud import matriz_score, mensajes_compartidos, por_palabras
from .tipos import Ventana
from .ventanas import dias_entre, geometria

# Mensajes en común a partir de los cuales un par de ventanas cuenta como
# superpuesto: ahí se mide el acuerdo de las palabras con los mensajes.
MIN_COMPARTIDOS = 30

TIPOS_DE_EVENTO = ("nace", "muere", "continua", "se_divide", "se_fusiona")
# Qué vínculos arman las corrientes y los eventos.
# - "conectadas": todos. Lo conectado a través de otros es la misma corriente.
# - "mutuas": solo los mejores pares mutuos. Da cadenas de un tópico por ventana.
MODOS_DE_CORRIENTES = ("conectadas", "mutuas")


@dataclass(frozen=True)
class Vinculo:
    """Un par de tópicos de dos ventanas que son el mismo tema."""

    desde: tuple[int, int]  # (ventana, posición del tópico en la ventana)
    hasta: tuple[int, int]
    score: float

    @property
    def salto(self) -> int:
        """Cuántas ventanas se saltearon: 0 entre ventanas consecutivas."""
        return self.hasta[0] - self.desde[0] - 1


@dataclass(frozen=True)
class Evento:
    tipo: str
    ventana: int
    topico: int
    con: tuple[tuple[int, int], ...] = ()  # sucesores (divide) o predecesores (fusiona)


@dataclass
class Corriente:
    """Tópicos conectados a lo largo de la serie."""

    id: int
    miembros: list[tuple[int, int]]
    nombre: str
    mensajes: dict[int, int]  # ventana -> mensajes de sus tópicos en esa ventana
    unicos: int = 0  # mensajes distintos en toda la corriente: con ventanas superpuestas, menos que la suma

    @property
    def ventanas(self) -> list[int]:
        return sorted({v for v, _ in self.miembros})

    @property
    def largo(self) -> int:
        return len(self.ventanas)

    @property
    def huecos(self) -> int:
        """Ventanas del medio en las que el tema no aparece."""
        v = self.ventanas
        return (v[-1] - v[0] + 1) - len(v)


@dataclass
class Analisis:
    ventanas: list[Ventana]
    metodo: str
    umbral: float
    modo_corrientes: str = "conectadas"
    medidas: list[list[str]] = field(default_factory=list)  # por par consecutivo
    vinculos: list[Vinculo] = field(default_factory=list)  # todos, con cualquier modo
    eventos: list[Evento] = field(default_factory=list)
    corrientes: list[Corriente] = field(default_factory=list)
    advertencias: list[str] = field(default_factory=list)
    # Por cada par de ventanas consecutivas que comparten mensajes (se superponen):
    # cuánto encuentran las palabras el mismo par que los mensajes. Ver `controles`.
    acuerdos: list[dict[str, Any]] = field(default_factory=list)
    # Pares que pasaban el umbral salteando una ventana y no se vincularon, porque por
    # palabras los dos tenían un par en una ventana del medio.
    saltos_descartados: int = 0

    @property
    def vinculos_usados(self) -> list[Vinculo]:
        """Los vínculos del modo elegido: de ellos salen las corrientes y los eventos."""
        return _vinculos_del_modo(self.vinculos, self.modo_corrientes)

    def dias(self, corriente: Corriente) -> int | None:
        """Cuántos días cubre la corriente, del inicio de su primera ventana al fin de la
        última. Es lo que se compara entre series con distinta superposición: el
        largo en ventanas depende de cada cuánto empieza una."""
        return dias_entre(self.ventanas, corriente.ventanas[0], corriente.ventanas[-1])

    def resumen(self) -> dict[str, Any]:
        """Números para mirar de un vistazo. Los mensajes se cuentan una sola vez
        aunque caigan en dos ventanas."""
        largos = [h.largo for h in self.corrientes]
        persistentes = [h for h in self.corrientes if h.largo >= 2]
        con_corriente: set[int] = set()
        for h in persistentes:
            for w, k in h.miembros:
                con_corriente |= self.ventanas[w].topicos[k].mensajes
        con_tema: set[int] = set()
        for v in self.ventanas:
            for k in v.indices_validos():
                con_tema |= v.topicos[k].mensajes
        dias = [d for d in (self.dias(h) for h in persistentes) if d is not None]
        eventos, tasa_nace, tasa_muere = _conteo_de_eventos(self.ventanas, self.eventos)
        usados = self.vinculos_usados
        return {
            "ventanas": len(self.ventanas),
            "topicos": sum(len(v.indices_validos()) for v in self.ventanas),
            "vinculos": len(usados),
            "vinculos_con_salto": sum(1 for x in usados if x.salto > 0),
            "vinculos_de_todos_los_modos": len(self.vinculos),
            "saltos_descartados": self.saltos_descartados,
            "eventos": eventos,
            "tasa_nace": tasa_nace,
            "tasa_muere": tasa_muere,
            "corrientes": len(self.corrientes),
            "corrientes_de_2_o_mas": len(persistentes),
            "largo_medio": round(mean(largos), 2) if largos else 0,
            "largo_mediano": median(largos) if largos else 0,
            "largo_maximo": max(largos, default=0),
            "dias_medio": round(mean(dias), 1) if dias else None,
            "dias_mediano": median(dias) if dias else None,
            "dias_maximo": max(dias, default=None),
            "mensajes_con_tema": len(con_tema),
            "mensajes_en_corrientes_persistentes": len(con_corriente),
            "proporcion_en_corrientes_persistentes": round(len(con_corriente) / len(con_tema), 3) if con_tema else 0.0,
            "sin_topico_por_ventana": [
                {"ventana": i, "mensajes": v.sin_topico,
                 "proporcion": round(v.sin_topico / v.total, 3) if v.total else 0.0,
                 "mensajes_sin_contenido": v.sin_contenido,
                 "topicos_sin_contenido": sum(1 for t in v.topicos if t.sin_contenido)}
                for i, v in enumerate(self.ventanas)
            ],
            "advertencias": len(self.advertencias),
        }

    def a_dict(self) -> dict[str, Any]:
        """Todo el análisis en tipos de JSON, sin los conjuntos de mensajes."""
        return {
            "metodo": self.metodo,
            "umbral": self.umbral,
            "modo_corrientes": self.modo_corrientes,
            "medidas_por_par": self.medidas,
            "acuerdos": self.acuerdos,
            "ventanas": [
                {
                    "ventana": i, "id_r": v.id_r, "etiqueta": v.etiqueta,
                    "total": v.total, "sin_topico": v.sin_topico, "sin_contenido": v.sin_contenido,
                    "topicos": [
                        {"posicion": k, "id_dt": t.id_dt, "nombre": t.nombre, "mensajes": t.n,
                         "es_outlier": t.es_outlier, "sin_contenido": t.sin_contenido}
                        for k, t in enumerate(v.topicos)
                    ],
                }
                for i, v in enumerate(self.ventanas)
            ],
            "vinculos": [
                {"desde": list(x.desde), "hasta": list(x.hasta), "score": round(x.score, 4),
                 "salto": x.salto}
                for x in self.vinculos_usados
            ],
            "eventos": [
                {"tipo": e.tipo, "ventana": e.ventana, "topico": e.topico, "con": [list(c) for c in e.con]}
                for e in self.eventos
            ],
            "corrientes": [
                {"id": h.id, "nombre": h.nombre, "largo": h.largo, "huecos": h.huecos,
                 "dias": self.dias(h), "unicos": h.unicos,
                 "miembros": [list(m) for m in h.miembros],
                 "mensajes": {str(v): n for v, n in sorted(h.mensajes.items())}}
                for h in self.corrientes
            ],
            "advertencias": self.advertencias,
            "resumen": self.resumen(),
        }


def _clasificar(ventanas: list[Ventana], vinculos: list[Vinculo]) -> list[Evento]:
    sucesores: dict[tuple[int, int], list[tuple[int, int]]] = defaultdict(list)
    predecesores: dict[tuple[int, int], list[tuple[int, int]]] = defaultdict(list)
    for v in vinculos:
        sucesores[v.desde].append(v.hasta)
        predecesores[v.hasta].append(v.desde)

    eventos: list[Evento] = []
    ultima = len(ventanas) - 1
    for w, ventana in enumerate(ventanas):
        for k in ventana.indices_validos():
            clave = (w, k)
            suc, pre = sorted(sucesores.get(clave, [])), sorted(predecesores.get(clave, []))
            if not pre and w > 0:
                eventos.append(Evento("nace", w, k))
            if not suc and w < ultima:
                eventos.append(Evento("muere", w, k))
            if pre and suc:
                eventos.append(Evento("continua", w, k))
            if len(suc) >= 2:
                eventos.append(Evento("se_divide", w, k, tuple(suc)))
            if len(pre) >= 2:
                eventos.append(Evento("se_fusiona", w, k, tuple(pre)))
    return eventos


def _conteo_de_eventos(ventanas: list[Ventana], eventos: list[Evento]) -> tuple[dict[str, int], float, float]:
    """Cuántos eventos hay de cada tipo, y las tasas de nacimiento y de muerte."""
    conteo = {t: sum(1 for e in eventos if e.tipo == t) for t in TIPOS_DE_EVENTO}
    # Nacer sólo se puede desde la segunda ventana, y morir hasta la anteúltima.
    pueden_nacer = sum(len(v.indices_validos()) for v in ventanas[1:])
    pueden_morir = sum(len(v.indices_validos()) for v in ventanas[:-1])
    return (
        conteo,
        round(conteo["nace"] / pueden_nacer, 3) if pueden_nacer else 0.0,
        round(conteo["muere"] / pueden_morir, 3) if pueden_morir else 0.0,
    )


def _corrientes(ventanas: list[Ventana], vinculos: list[Vinculo]) -> list[Corriente]:
    """Componentes conexos de los vínculos, ordenados de más largo a más corto."""
    padre: dict[tuple[int, int], tuple[int, int]] = {}

    def raiz(x):
        padre.setdefault(x, x)
        while padre[x] != x:
            padre[x] = padre[padre[x]]
            x = padre[x]
        return x

    for w, ventana in enumerate(ventanas):
        for k in ventana.indices_validos():
            raiz((w, k))
    for v in vinculos:
        padre[raiz(v.desde)] = raiz(v.hasta)

    grupos: dict[tuple[int, int], list[tuple[int, int]]] = defaultdict(list)
    for miembro in list(padre):
        grupos[raiz(miembro)].append(miembro)

    corrientes = []
    for miembros in grupos.values():
        miembros.sort()
        mensajes: dict[int, int] = defaultdict(int)
        unicos: set[int] = set()
        for w, k in miembros:
            mensajes[w] += ventanas[w].topicos[k].n
            unicos |= ventanas[w].topicos[k].mensajes
        w_max, k_max = max(miembros, key=lambda m: ventanas[m[0]].topicos[m[1]].n)
        corrientes.append(Corriente(0, miembros, ventanas[w_max].topicos[k_max].nombre, dict(mensajes), len(unicos)))
    corrientes.sort(key=lambda h: (-h.largo, -h.unicos))
    for n, corriente in enumerate(corrientes, start=1):
        corriente.id = n
    return corrientes


def mejores_pares_mutuos(vinculos: list[Vinculo]) -> list[Vinculo]:
    """Los vínculos en los que cada tópico es el más parecido del otro. Cada tópico
    queda con un vínculo como mucho en cada sentido, así que las corrientes que
    salen son cadenas: un tópico por ventana, sin aperturas ni uniones."""
    mejor_salida: dict[tuple[int, int], Vinculo] = {}
    mejor_entrada: dict[tuple[int, int], Vinculo] = {}
    for v in vinculos:
        if v.desde not in mejor_salida or v.score > mejor_salida[v.desde].score:
            mejor_salida[v.desde] = v
        if v.hasta not in mejor_entrada or v.score > mejor_entrada[v.hasta].score:
            mejor_entrada[v.hasta] = v
    return [v for v in vinculos if mejor_salida[v.desde] is v and mejor_entrada[v.hasta] is v]


def _vinculos_del_modo(vinculos: list[Vinculo], modo: str) -> list[Vinculo]:
    return mejores_pares_mutuos(vinculos) if modo == "mutuas" else vinculos


def comparar_modos(analisis: Analisis) -> dict[str, dict[str, Any]]:
    """Los números de las corrientes persistentes y de los eventos con cada modo,
    sobre los mismos vínculos: no hace falta volver a analizar para ver cuánto cambia."""
    ventanas = analisis.ventanas
    con_tema: set[int] = set()
    for v in ventanas:
        for k in v.indices_validos():
            con_tema |= v.topicos[k].mensajes
    resultado: dict[str, dict[str, Any]] = {}
    for modo in MODOS_DE_CORRIENTES:
        vinculos = _vinculos_del_modo(analisis.vinculos, modo)
        corrientes = _corrientes(ventanas, vinculos)
        eventos, tasa_nace, tasa_muere = _conteo_de_eventos(ventanas, _clasificar(ventanas, vinculos))
        persistentes = [c for c in corrientes if c.largo >= 2]
        con_corriente: set[int] = set()
        for c in persistentes:
            for w, k in c.miembros:
                con_corriente |= ventanas[w].topicos[k].mensajes
        dias = [d for d in (analisis.dias(c) for c in persistentes) if d is not None]
        resultado[modo] = {
            "vinculos": len(vinculos),
            "tasa_nace": tasa_nace,
            "tasa_muere": tasa_muere,
            "se_divide": eventos["se_divide"],
            "se_fusiona": eventos["se_fusiona"],
            "corrientes_persistentes": len(persistentes),
            "topicos_en_la_mayor": max((len(c.miembros) for c in persistentes), default=0),
            "max_topicos_por_ventana": max(
                (max(sum(1 for w, _ in c.miembros if w == v) for v in c.ventanas) for c in persistentes),
                default=0,
            ),
            "proporcion_en_corrientes_persistentes":
                round(len(con_corriente) / len(con_tema), 3) if con_tema else 0.0,
            "dias_mediano": median(dias) if dias else None,
            "dias_maximo": max(dias, default=None),
        }
    return resultado


def _estaban_en_el_medio(ventanas: list[Ventana], w_a: int, w_b: int, umbral: float) -> np.ndarray:
    """Qué pares `(tópico de w_a, tópico de w_b)` tienen, los dos, un par en una misma
    ventana del medio. Se mide por palabras porque es lo único comparable con el salto:
    entre ventanas seguidas el parecido combinado promedia con los mensajes, y un tema
    que siguió igual puede quedar bajo el umbral solo por eso."""
    a, b = ventanas[w_a], ventanas[w_b]
    estaban = np.zeros((len(a.topicos), len(b.topicos)), dtype=bool)
    for w_medio in range(w_a + 1, w_b):
        medio = ventanas[w_medio]
        if medio.topicos:
            estaban |= np.outer(por_palabras(a, medio).max(axis=1) >= umbral,
                                por_palabras(medio, b).max(axis=0) >= umbral)
    return estaban


def analizar(
    ventanas: list[Ventana],
    metodo: str = "palabras",
    umbral: float = 0.30,
    salto_max: int = 1,
    pesos: dict[str, float] | None = None,
    stopwords: Collection[str] | None = None,
    ruido_max: float = RUIDO_MAX,
    modo_corrientes: str = "conectadas",
) -> Analisis:
    """Vincula una serie de ventanas en orden cronológico.

    Args:
        ventanas: Las ventanas, de la más vieja a la más nueva.
        metodo: `"palabras"`, `"mensajes"`, `"centroide"` o `"combinado"` (ver
            `similitud.matriz_score`).
        umbral: Puntaje mínimo (0 a 1) para dar dos tópicos por el mismo tema.
        salto_max: Cuántas ventanas se puede saltear un tema y seguir siendo el
            mismo (0 = ninguna: si falta una semana, muere y renace).
        pesos: Pesos de cada medida en el método combinado.
        stopwords: Si se pasan, los tópicos con `ruido_max` o más de su peso en
            ellas se marcan `sin_contenido` (en el lugar) y no se vinculan.
        ruido_max: Ver `stopwords`.
        modo_corrientes: Ver `MODOS_DE_CORRIENTES`.

    Si las palabras clave no sirven (tópicos de puro ruido, o tan parecidos entre
    sí que no se distinguen), no falla: devuelve lo que pudo y lo avisa en
    `advertencias`.
    """
    if len(ventanas) < 2:
        raise ValueError("Hacen falta al menos dos ventanas para seguir un tema.")
    if not 0.0 < umbral <= 1.0:
        raise ValueError(f"umbral tiene que estar entre 0 y 1, no {umbral}.")
    if modo_corrientes not in MODOS_DE_CORRIENTES:
        raise ValueError(f"modo_corrientes tiene que ser uno de {MODOS_DE_CORRIENTES}, no {modo_corrientes}.")

    if stopwords:
        for ventana in ventanas:
            marcar_sin_contenido(ventana, stopwords, ruido_max)
    analisis = Analisis(ventanas=ventanas, metodo=metodo, umbral=umbral, modo_corrientes=modo_corrientes)
    analisis.advertencias = advertencias(ventanas, umbral, metodo in ("palabras", "combinado"))
    con_salida: set[tuple[int, int]] = set()
    con_entrada: set[tuple[int, int]] = set()

    def agregar(w_a: int, w_b: int, score: np.ndarray) -> None:
        for i, j in np.argwhere(score >= umbral):
            i, j = int(i), int(j)
            analisis.vinculos.append(Vinculo((w_a, i), (w_b, j), float(score[i, j])))
            con_salida.add((w_a, i))
            con_entrada.add((w_b, j))

    for w in range(len(ventanas) - 1):
        score, usadas = matriz_score(ventanas[w], ventanas[w + 1], metodo, pesos)
        analisis.medidas.append(usadas)
        agregar(w, w + 1, score)
        if mensajes_compartidos(ventanas[w], ventanas[w + 1]) >= MIN_COMPARTIDOS:
            acuerdo = acuerdo_con_mensajes(ventanas[w], ventanas[w + 1], "palabras")
            analisis.acuerdos.append({"desde": w, "hasta": w + 1, **acuerdo})

    # Los que quedaron sin vincular pueden ser un tema que faltó una ventana, salvo que
    # los dos tuvieran un par en el medio: ahí el tema no faltó.
    for brecha in range(2, salto_max + 2):
        for w in range(len(ventanas) - brecha):
            sin_sucesor = [k for k in ventanas[w].indices_validos() if (w, k) not in con_salida]
            sin_predecesor = [k for k in ventanas[w + brecha].indices_validos()
                              if (w + brecha, k) not in con_entrada]
            if not sin_sucesor or not sin_predecesor:
                continue
            score, _ = matriz_score(ventanas[w], ventanas[w + brecha], metodo, pesos)
            permitido = np.zeros_like(score, dtype=bool)
            permitido[np.ix_(sin_sucesor, sin_predecesor)] = True
            estaban = _estaban_en_el_medio(ventanas, w, w + brecha, umbral)
            analisis.saltos_descartados += int((permitido & estaban & (score >= umbral)).sum())
            agregar(w, w + brecha, np.where(permitido & ~estaban, score, 0.0))

    analisis.vinculos.sort(key=lambda x: (x.desde, x.hasta))
    usados = analisis.vinculos_usados
    analisis.eventos = _clasificar(ventanas, usados)
    analisis.corrientes = _corrientes(ventanas, usados)
    return analisis


# Lo que se compara entre la serie completa y sus subseries sin superposición. Las
# cantidades absolutas (corrientes, vínculos) no se comparan: una subserie tiene menos
# ventanas. Las duraciones van en días, porque en ventanas dependen del paso.
CLAVES_COMPARABLES = (
    "ventanas", "topicos", "corrientes_de_2_o_mas", "dias_medio", "dias_mediano", "dias_maximo",
    "tasa_nace", "tasa_muere", "proporcion_en_corrientes_persistentes",
)


def _comparables(resumen: dict[str, Any]) -> dict[str, Any]:
    return {clave: resumen[clave] for clave in CLAVES_COMPARABLES}


def comparar_sin_superposicion(
    analisis: Analisis,
    salto_max: int = 1,
    pesos: dict[str, float] | None = None,
) -> dict[str, Any] | None:
    """La misma serie analizada sin superposición, para ver cuánto de la
    continuidad la pone el hecho de que las ventanas compartan mensajes.

    Se toma una ventana cada `m` (el menor `m` con el que ya no se pisan) y se
    analiza cada una de las `m` subseries con los mismos parámetros. El salto
    permitido se convierte a la misma cantidad de días: con 6/3, faltar una
    ventana de la serie completa son 3 días, menos que una ventana de la subserie,
    así que ahí el salto es 0. Una subserie sin superposición no tiene mensajes en
    común: con el método `combinado` usa sólo las palabras, y con `mensajes` no se
    puede.

    Returns:
        `None` si las ventanas no se pisan o les faltan fechas. Si no: la
        `geometria` de la serie, `completa` (los números comparables de
        `analisis`), `subseries` (los de cada una, con qué ventanas tiene) y
        `promedio` (de las subseries).
    """
    geo = geometria(analisis.ventanas)
    if geo is None or geo.salto <= 1 or analisis.metodo == "mensajes":
        return None

    m = geo.salto
    subseries = []
    for desde in range(m):
        indices = list(range(desde, len(analisis.ventanas), m))
        if len(indices) < 2:
            continue
        sub = analizar(
            [analisis.ventanas[i] for i in indices], analisis.metodo, analisis.umbral,
            salto_max // m, pesos, modo_corrientes=analisis.modo_corrientes,
        )
        subseries.append({"ventanas": indices, "resumen": _comparables(sub.resumen())})
    if not subseries:
        return None

    promedio: dict[str, Any] = {}
    for clave in CLAVES_COMPARABLES:
        valores = [s["resumen"][clave] for s in subseries if s["resumen"][clave] is not None]
        promedio[clave] = round(mean(valores), 3) if valores else None
    return {
        "geometria": {"largo": geo.largo, "paso": geo.paso, "superposicion": geo.superposicion,
                      "regular": geo.regular, "cada": m},
        "completa": _comparables(analisis.resumen()),
        "subseries": subseries,
        "promedio": promedio,
    }
