"""
Línea de comandos de la evolución de tópicos (solo lectura)
===========================================================
Desde `backend/`:

    python -m lib.topic_evolution control --a 13 --b 15
    python -m lib.topic_evolution serie --runs 21,22,31 --metodo palabras --salida salida/

`control` compara dos runs sobre el mismo período y mide si la medida por palabras
encuentra los mismos pares que los mensajes. `serie` vincula varios runs en orden
cronológico. Ninguno escribe en la base.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import METODOS, MODOS_DE_CORRIENTES, acuerdo_con_mensajes, analizar
from .lectura import STOPWORDS_POR_DEFECTO as _STOPWORDS_POR_DEFECTO
from .lectura import cargar_stopwords, leer_serie
from .similitud import por_mensajes
from .tipos import Ventana
from .vinculos import Analisis, comparar_sin_superposicion


STOPWORDS_POR_DEFECTO = ",".join(_STOPWORDS_POR_DEFECTO)


def _stopwords(nombres: str) -> set[str]:
    palabras, faltantes = cargar_stopwords([n.strip() for n in nombres.split(",") if n.strip()])
    for nombre in faltantes:
        print(f"aviso: no está {nombre} en lib/preprocessing/hardware: se sigue sin esa lista", file=sys.stderr)
    return palabras


def _sesion():
    from lib.db_manager.database import SessionLocal

    return SessionLocal()


def _texto_serie(analisis: Analisis) -> str:
    r = analisis.resumen()
    lineas = [
        f"Método: {analisis.metodo} (umbral {analisis.umbral}, corrientes {analisis.modo_corrientes}); medidas por par de ventanas: "
        f"{analisis.medidas}",
        "",
        f"{'#':>2}  {'run':>4}  {'ventana':<24} {'temas':>6} {'sin contenido':>14} {'mensajes':>9} {'sin tópico':>11}",
    ]
    for i, v in enumerate(analisis.ventanas):
        ruido = sum(1 for t in v.topicos if t.sin_contenido)
        lineas.append(
            f"{i:>2}  {v.id_r:>4}  {v.etiqueta:<24} {len(v.indices_validos()):>6} {ruido:>14} {v.total:>9} "
            f"{(v.sin_topico / v.total if v.total else 0):>10.0%}"
        )
    if analisis.advertencias:
        lineas += ["", "ADVERTENCIAS:"] + [f"  ⚠ {a}" for a in analisis.advertencias]
    e = r["eventos"]
    lineas += [
        "",
        f"Vínculos: {r['vinculos']} ({r['vinculos_con_salto']} saltando una ventana)",
        f"Eventos: nacen {e['nace']}, mueren {e['muere']}, continúan {e['continua']}, "
        f"se dividen {e['se_divide']}, se fusionan {e['se_fusiona']}",
        f"Corrientes: {r['corrientes']} en total, {r['corrientes_de_2_o_mas']} de 2 ventanas o más "
        f"(largo medio {r['largo_medio']}, máximo {r['largo_maximo']}); "
        f"{r['proporcion_en_corrientes_persistentes']:.0%} de los mensajes con tema están en una corriente persistente",
        "",
        "Corrientes más largas:",
    ]
    for corriente in [h for h in analisis.corrientes if h.largo >= 2][:15]:
        presencia = "".join("█" if w in corriente.ventanas else "·" for w in range(len(analisis.ventanas)))
        lineas.append(f"  #{corriente.id:<3} {presencia}  largo {corriente.largo}, huecos {corriente.huecos}  {corriente.nombre[:60]}")
    if analisis.acuerdos:
        lineas += ["", "Acuerdo de las palabras con los mensajes en las ventanas que se superponen:"]
        for a in analisis.acuerdos:
            lineas.append(
                f"  {a['desde']}→{a['hasta']}: {a['mensajes_compartidos']} mensajes en común, "
                f"{a['evaluados']} tópicos con par claro, acierta el 1.º {a['tasa_1']}, entre los 3 primeros {a['tasa_3']}"
            )
    return "\n".join(lineas)


def _texto_comparacion(c: dict) -> str:
    g = c["geometria"]
    columnas = ["completa"] + [f"cada {g['cada']} desde {s['ventanas'][0]}" for s in c["subseries"]] + ["promedio"]
    filas = [c["completa"]] + [s["resumen"] for s in c["subseries"]] + [c["promedio"]]
    lineas = [
        f"Sin superposición (ventanas de {g['largo']} días que avanzan {g['paso']}: se toma una cada {g['cada']}):",
        f"  {'':<34}" + "".join(f"{col:>20}" for col in columnas),
    ]
    for clave in filas[0]:
        lineas.append(f"  {clave:<34}" + "".join(f"{str(f[clave]):>20}" for f in filas))
    return "\n".join(lineas)


def _control(args: argparse.Namespace) -> int:
    with _sesion() as session:
        a, b = leer_serie(session, [args.a, args.b])
    print(f"Run {a.id_r} ({a.etiqueta}, {len(a.indices_validos())} temas) contra "
          f"run {b.id_r} ({b.etiqueta}, {len(b.indices_validos())} temas)")
    try:
        resultado = acuerdo_con_mensajes(a, b, args.medida, args.min_referencia)
    except ValueError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    print(json.dumps(resultado, ensure_ascii=False, indent=2))
    referencia = por_mensajes(a, b)
    fuertes = int((referencia.max(axis=1) >= args.min_referencia).sum())
    print(f"\nTópicos de {a.id_r} con un par claro por mensajes (≥ {args.min_referencia}): "
          f"{fuertes} de {len(a.indices_validos())}")
    return 0


def _serie(args: argparse.Namespace) -> int:
    ids = [int(x) for x in args.runs.split(",") if x.strip()]
    with _sesion() as session:
        # Los mensajes se cargan siempre: la medida por palabras no los necesita, pero
        # el tamaño de cada tema y el volumen por ventana salen de ellos.
        ventanas: list[Ventana] = leer_serie(session, ids)
    try:
        stopwords = None if args.sin_filtro_ruido else _stopwords(args.stopwords)
        analisis = analizar(ventanas, args.metodo, args.umbral, args.salto, args.k, stopwords=stopwords,
                           modo_corrientes=args.corrientes)
    except ValueError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    print(_texto_serie(analisis))
    comparacion = comparar_sin_superposicion(analisis, args.salto, args.k)
    if comparacion:
        print("\n" + _texto_comparacion(comparacion))
    if args.salida:
        carpeta = Path(args.salida)
        carpeta.mkdir(parents=True, exist_ok=True)
        ruta = carpeta / f"serie_{'_'.join(map(str, ids))}.json"
        datos = analisis.a_dict() | {"comparacion": comparacion}
        ruta.write_text(json.dumps(datos, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"\nGuardado en {ruta}")
    return 0


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(prog="python -m lib.topic_evolution", description=__doc__.split("\n")[1])
    sub = parser.add_subparsers(dest="comando", required=True)

    c = sub.add_parser("control", help="Dos runs sobre el mismo período: la medida contra los mensajes.")
    c.add_argument("--a", type=int, required=True, help="id del primer run")
    c.add_argument("--b", type=int, required=True, help="id del segundo run")
    c.add_argument("--medida", default="palabras", choices=[m for m in METODOS if m != "mensajes"])
    c.add_argument("--min-referencia", type=float, default=0.5,
                   help="puntaje mínimo por mensajes para que un par cuente como claro")
    c.set_defaults(funcion=_control)

    s = sub.add_parser("serie", help="Vincular varios runs en orden cronológico.")
    s.add_argument("--runs", required=True, help="ids separados por coma")
    s.add_argument("--metodo", default="palabras", choices=list(METODOS) + ["combinado"])
    s.add_argument("--umbral", type=float, default=0.30)
    s.add_argument("--salto", type=int, default=1,
                   help="ventanas (no semanas) que un tema puede faltar y seguir siendo el mismo")
    s.add_argument("-k", type=int, default=3, help="máximo de vínculos por tópico")
    s.add_argument("--corrientes", default="conectadas", choices=MODOS_DE_CORRIENTES,
                   help="qué vínculos arman las corrientes: todos o solo los mejores pares mutuos")
    s.add_argument("--stopwords", default=STOPWORDS_POR_DEFECTO,
                   help="listas de lib/preprocessing/hardware para detectar tópicos de ruido (separadas por coma)")
    s.add_argument("--sin-filtro-ruido", action="store_true",
                   help="no marcar como «sin contenido» los tópicos que son casi puro stopword")
    s.add_argument("--salida", help="carpeta donde guardar el análisis en JSON")
    s.set_defaults(funcion=_serie)

    args = parser.parse_args(argv)
    return args.funcion(args)


if __name__ == "__main__":
    raise SystemExit(main())
