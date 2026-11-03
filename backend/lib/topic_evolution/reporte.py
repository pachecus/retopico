"""
El reporte que consume la pestaña de Evolución
==============================================
Junta en un solo diccionario (tipos de JSON) todo lo que hace falta para
mirar una serie: las ventanas, las corrientes con su volumen por semana, sus palabras
y su desglose por red social y por foro, los eventos con nombres legibles y los
vínculos para el diagrama de flujo.

`construir_reporte` es puro (recibe el análisis y los conteos por fuente ya
leídos), así se prueba sin base. `armar_reporte` es el que lee de la base, en
solo lectura, y lo llama la API.

Las corrientes del reporte son las persistentes (2 ventanas o más), de mayor a menor
volumen y hasta `max_corrientes`: miles de temas de una sola semana no se pueden
mirar y recargarían todo. Sus totales sí están en `resumen`.

El volumen de una corriente es `unicos`: sus mensajes distintos. Con ventanas
superpuestas un mensaje está en dos ventanas, y la suma de `mensajes` (que es por
ventana) lo contaría dos veces.
"""

from __future__ import annotations

from collections import defaultdict
from typing import Any, Collection

from .lectura import cargar_stopwords, leer_serie
from .tipos import TopicoVentana, Ventana
from .ventanas import geometria
from .vinculos import Analisis, analizar, comparar_modos, comparar_sin_superposicion

PALABRAS_DE_ETIQUETA = 3
PALABRAS_POR_TOPICO = 8


def palabras_utiles(topico: TopicoVentana, stopwords: Collection[str], n: int) -> list[str]:
    """Las `n` palabras de más peso, sin stopwords (salvo que no quede otra)."""
    ordenadas = [p for p, _ in sorted(topico.palabras.items(), key=lambda kv: -kv[1])]
    utiles = [p for p in ordenadas if p not in stopwords]
    return (utiles or ordenadas)[:n]


def etiqueta_de(topico: TopicoVentana, stopwords: Collection[str]) -> str:
    """Cómo se nombra un tópico en pantalla: sus primeras palabras útiles."""
    if topico.es_outlier:
        return "Sin tópico"
    palabras = palabras_utiles(topico, stopwords, PALABRAS_DE_ETIQUETA)
    return " · ".join(palabras) or topico.nombre or f"tópico {topico.id_dt}"


def avisos_de_serie(ventanas: list[Ventana]) -> list[str]:
    """Lo que mezcla la serie y le quita sentido a comparar: configuraciones
    distintas del modelo, ventanas sin fechas o dispuestas de forma irregular, o
    días que ninguna ventana cubre. Que las ventanas se superpongan no es un
    problema: es una forma de armar la serie."""
    avisos: list[str] = []
    configuraciones = {
        (v.meta.get("id_mdl"), repr(sorted((v.meta.get("params_mi") or {}).items()))) for v in ventanas
    }
    if len(configuraciones) > 1:
        avisos.append(
            f"Las {len(ventanas)} ventanas vienen de {len(configuraciones)} configuraciones distintas del "
            "modelo (otro algoritmo u otros parámetros). Cambia la granularidad de los tópicos y los "
            "nacimientos y muertes son en buena parte un artefacto: una serie tiene que usar la misma "
            "configuración en todas las ventanas."
        )
    geo = geometria(ventanas)
    if any(not (v.meta.get("desde") and v.meta.get("hasta")) for v in ventanas):
        avisos.append("Alguna ventana no tiene fechas en el run: el orden es el que se eligió, no el cronológico.")
    elif geo is None:
        avisos.append("Hay ventanas que empiezan el mismo día: no forman una serie.")
    else:
        if not geo.regular:
            avisos.append(
                "Las ventanas no tienen todas el mismo largo o no avanzan siempre la misma cantidad de días: "
                "los temas de una ventana más larga se ven más grandes y duran más, y eso se confunde con evolución."
            )
        if geo.paso > geo.largo:
            avisos.append(
                f"Entre una ventana y la siguiente quedan {geo.paso - geo.largo} día(s) sin cubrir: un tema que "
                "ocurra solo ahí no aparece."
            )
    tamanios = [v.total for v in ventanas if v.total]
    if tamanios and max(tamanios) > 2 * min(tamanios):
        avisos.append(
            f"Las ventanas tienen tamaños muy distintos (de {min(tamanios):,} a {max(tamanios):,} mensajes): "
            "un modelo con más mensajes encuentra más tópicos, y eso se confunde con evolución."
        )
    return avisos


def _fuentes_por_topico(filas: list[dict]) -> dict[int, list[dict]]:
    por_topico: dict[int, list[dict]] = defaultdict(list)
    for fila in filas:
        por_topico[fila["id_dt"]].append(fila)
    return por_topico


def construir_reporte(
    analisis: Analisis,
    fuentes: dict[int, list[dict]],
    avisos: list[str],
    stopwords: Collection[str] = (),
    max_corrientes: int = 80,
    comparacion: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """El reporte a partir del análisis y de los mensajes por (red, foro, tópico).

    Args:
        fuentes: `{id_r: filas}` con las filas de `crud.topic_counts_by_source`
            (`source`, `forum`, `id_dt`, `messages`). Vacío si no se cargaron: el
            reporte sale igual, sin el desglose por red y por foro.
        avisos: Los del análisis y los de la serie, para mostrar arriba.
        max_corrientes: Cuántas corrientes persistentes incluir.
        comparacion: La de `comparar_sin_superposicion`, o `None` si las ventanas
            no se pisan.
    """
    ventanas = analisis.ventanas
    n = len(ventanas)
    por_dt = {v.id_r: _fuentes_por_topico(fuentes.get(v.id_r, [])) for v in ventanas}

    # Totales de cada red y foro por ventana, con todos los tópicos y el grupo
    # sin tópico: sirven para ver qué parte de un foro cae en cada corriente.
    totales_red: dict[str, list[int]] = defaultdict(lambda: [0] * n)
    totales_foro: dict[str, list[int]] = defaultdict(lambda: [0] * n)
    for w, v in enumerate(ventanas):
        for filas in por_dt[v.id_r].values():
            for fila in filas:
                totales_red[fila["source"]][w] += fila["messages"]
                totales_foro[f"{fila['source']} / {fila['forum']}"][w] += fila["messages"]

    def nombre_del_topico(w: int, k: int) -> str:
        return etiqueta_de(ventanas[w].topicos[k], stopwords)

    corrientes_persistentes = [h for h in analisis.corrientes if h.largo >= 2]
    corrientes_persistentes.sort(key=lambda h: -h.unicos)
    corrientes_json = []
    for corriente in corrientes_persistentes[:max_corrientes]:
        por_red: dict[str, list[int]] = defaultdict(lambda: [0] * n)
        por_foro: dict[str, list[int]] = defaultdict(lambda: [0] * n)
        topicos: dict[str, list[dict]] = defaultdict(list)
        mayor_por_ventana: dict[int, tuple[int, int]] = {}
        for w, k in corriente.miembros:
            t = ventanas[w].topicos[k]
            topicos[str(w)].append({"etiqueta": nombre_del_topico(w, k), "mensajes": t.n, "id_dt": t.id_dt})
            if w not in mayor_por_ventana or t.n > ventanas[w].topicos[mayor_por_ventana[w][1]].n:
                mayor_por_ventana[w] = (w, k)
            for fila in por_dt[ventanas[w].id_r].get(t.id_dt, []):
                por_red[fila["source"]][w] += fila["messages"]
                por_foro[f"{fila['source']} / {fila['forum']}"][w] += fila["messages"]
        mayor = max(corriente.miembros, key=lambda m: ventanas[m[0]].topicos[m[1]].n)
        corrientes_json.append({
            "id": corriente.id,
            "etiqueta": nombre_del_topico(*mayor),
            "largo": corriente.largo,
            "huecos": corriente.huecos,
            "dias": analisis.dias(corriente),
            "unicos": corriente.unicos,
            "primera": corriente.ventanas[0],
            "ultima": corriente.ventanas[-1],
            "mensajes": [corriente.mensajes.get(w, 0) for w in range(n)],
            "palabras": {
                str(w): palabras_utiles(ventanas[w].topicos[k], stopwords, PALABRAS_POR_TOPICO)
                for w, (_, k) in mayor_por_ventana.items()
            },
            "topicos": dict(topicos),
            "redes": dict(por_red),
            "foros": dict(por_foro),
        })

    parecido = {(x.desde, x.hasta): x.score for x in analisis.vinculos}

    def evento_json(e) -> dict[str, Any]:
        t = ventanas[e.ventana].topicos[e.topico]
        clave = (e.ventana, e.topico)

        def con_json(w: int, k: int) -> dict[str, Any]:
            # Un sucesor (se divide) va después del tema; un predecesor (se fusiona), antes.
            par = (clave, (w, k)) if e.tipo == "se_divide" else ((w, k), clave)
            return {"ventana": w, "etiqueta": nombre_del_topico(w, k), "mensajes": ventanas[w].topicos[k].n,
                    "parecido": round(parecido[par], 4)}

        return {
            "tipo": e.tipo, "ventana": e.ventana, "etiqueta": nombre_del_topico(e.ventana, e.topico),
            "mensajes": t.n,
            "con": [con_json(w, k) for w, k in e.con],
        }

    geo = geometria(ventanas)
    return {
        "config": {"metodo": analisis.metodo, "umbral": analisis.umbral,
                   "modo_corrientes": analisis.modo_corrientes},
        "comparacion_modos": comparar_modos(analisis),
        "geometria": (
            {"largo": geo.largo, "paso": geo.paso, "superposicion": geo.superposicion, "regular": geo.regular}
            if geo else None
        ),
        "advertencias": avisos,
        "resumen": analisis.resumen(),
        "medidas_por_par": analisis.medidas,
        "acuerdos": analisis.acuerdos,
        "comparacion": comparacion,
        "ventanas": [
            {
                "ventana": w, "id_r": v.id_r, "etiqueta": v.etiqueta,
                "desde": v.meta.get("desde"), "hasta": v.meta.get("hasta"),
                "instancia": v.meta.get("instancia"),
                "total": v.total, "sin_topico": v.sin_topico, "sin_contenido": v.sin_contenido,
                "topicos": [
                    {"posicion": k, "id_dt": t.id_dt, "etiqueta": etiqueta_de(t, stopwords),
                     "mensajes": t.n, "es_outlier": t.es_outlier, "sin_contenido": t.sin_contenido}
                    for k, t in enumerate(v.topicos)
                ],
            }
            for w, v in enumerate(ventanas)
        ],
        "corrientes": corrientes_json,
        "corrientes_persistentes": len(corrientes_persistentes),
        "vinculos": [
            {"desde": list(x.desde), "hasta": list(x.hasta), "score": round(x.score, 4), "salto": x.salto}
            for x in analisis.vinculos
        ],
        "eventos": [evento_json(e) for e in analisis.eventos if e.tipo != "continua"],
        "totales": {"redes": dict(totales_red), "foros": dict(totales_foro)},
    }


def armar_reporte(
    session,
    ids_r: list[int],
    metodo: str = "palabras",
    umbral: float = 0.30,
    salto_max: int = 1,
    max_por_topico: int = 3,
    filtrar_ruido: bool = True,
    max_corrientes: int = 80,
    con_fuentes: bool = True,
    modo_corrientes: str = "conectadas",
) -> dict[str, Any]:
    """Lee los runs, los analiza y arma el reporte. Solo lectura.

    Raises:
        LookupError: Si algún run no existe o no tiene tópicos guardados.
        ValueError: Si hay menos de dos runs o un parámetro es inválido.
    """
    from lib.db_manager import crud

    ventanas = leer_serie(session, ids_r)
    avisos: list[str] = []
    stopwords: set[str] = set()
    if filtrar_ruido:
        stopwords, faltantes = cargar_stopwords()
        if faltantes:
            avisos.append(
                f"No se encontraron las listas de stopwords {', '.join(faltantes)} en "
                "lib/preprocessing/hardware: no se pudieron detectar tópicos de ruido ni limpiar las "
                "palabras de los nombres."
            )
    analisis = analizar(
        ventanas, metodo, umbral, salto_max, max_por_topico, stopwords=stopwords or None,
        modo_corrientes=modo_corrientes,
    )
    comparacion = comparar_sin_superposicion(analisis, salto_max, max_por_topico)
    avisos = avisos_de_serie(ventanas) + analisis.advertencias + avisos
    fuentes = {v.id_r: crud.topic_counts_by_source(session, v.id_r) for v in ventanas} if con_fuentes else {}
    return construir_reporte(analisis, fuentes, avisos, stopwords, max_corrientes, comparacion)
