"""Referencias guardadas: lo que la API y `crud` devolvían en un momento dado, para
notar cuando algo cambia sin querer.

Hay dos formas de comparar una respuesta con su referencia:

- **Valor** (`comparar_valor`): igualdad exacta. Para lo que sólo depende del corpus
  del 2019 o del código: conteos, estadísticas, el esquema OpenAPI, las firmas.
- **Forma** (`comparar_forma`): las mismas claves y los mismos tipos, sin mirar los
  valores. Para lo que depende de qué runs hay en la base de prueba (ids, fechas,
  los tópicos que encontró el modelo). Detecta un campo que desaparece, que aparece,
  que cambia de nombre o que cambia de tipo.

Las referencias están en `tests/referencias/`. Para regenerarlas después de un
cambio intencional (ver README.md, "Referencias"):

    docker compose -f docker-compose.test.yml run --rm -e ACTUALIZAR_REFERENCIAS=1 tests pytest -m referencias

El código está montado en sólo lectura, así que las nuevas quedan en
`tests/cobertura/referencias/`: se revisan con `git diff --no-index` contra las
actuales y se copian a mano.
"""

import json
import os
from pathlib import Path

REFERENCIAS = Path(__file__).resolve().parent / "referencias"
NUEVAS = Path(__file__).resolve().parent / "cobertura" / "referencias"
ACTUALIZAR = os.getenv("ACTUALIZAR_REFERENCIAS") == "1"

# Cómo se llama en la forma lo que hay adentro de un diccionario indexado por id
# (`{"12": ..., "13": ...}`): las claves cambian con los datos, la forma de los valores no.
POR_ID = "<id>"
# Los tipos sueltos de un nodo que además puede ser un objeto (`null` casi siempre).
ADEMAS = "<además>"


def _texto(valor) -> str:
    return json.dumps(valor, ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def _guardar(nombre: str, valor) -> None:
    NUEVAS.mkdir(parents=True, exist_ok=True)
    (NUEVAS / f"{nombre}.json").write_text(_texto(valor), encoding="utf-8")


def _leer(nombre: str):
    archivo = REFERENCIAS / f"{nombre}.json"
    assert archivo.is_file(), (
        f"Falta la referencia {archivo.name}. Generala con ACTUALIZAR_REFERENCIAS=1 (ver tests/contratos.py).")
    return json.loads(archivo.read_text(encoding="utf-8"))


def como_json(valor):
    """El valor como queda después de viajar por JSON: tuplas a listas, claves a texto."""
    return json.loads(json.dumps(valor, default=str))


# ── Por valor ────────────────────────────────────────────────────────────────

def diferencias_de_valor(esperado, actual, ruta="") -> list[str]:
    """Dónde difieren dos valores de JSON, con la ruta de cada diferencia."""
    if isinstance(esperado, dict) and isinstance(actual, dict):
        difs = []
        for clave in sorted(set(esperado) | set(actual)):
            if clave not in actual:
                difs.append(f"{ruta}.{clave}: ya no está")
            elif clave not in esperado:
                difs.append(f"{ruta}.{clave}: es nueva")
            else:
                difs += diferencias_de_valor(esperado[clave], actual[clave], f"{ruta}.{clave}")
        return difs
    if isinstance(esperado, list) and isinstance(actual, list):
        if len(esperado) != len(actual):
            return [f"{ruta}: tenía {len(esperado)} elementos y tiene {len(actual)}"]
        return [d for i, (e, a) in enumerate(zip(esperado, actual)) for d in diferencias_de_valor(e, a, f"{ruta}[{i}]")]
    if esperado != actual or type(esperado) is not type(actual):
        return [f"{ruta}: era {esperado!r} y es {actual!r}"]
    return []


def comparar_valor(nombre: str, valor) -> None:
    valor = como_json(valor)
    if ACTUALIZAR:
        _guardar(nombre, valor)
        return
    difs = diferencias_de_valor(_leer(nombre), valor)
    assert not difs, f"{nombre} cambió en {len(difs)} lugar(es):\n" + "\n".join(difs[:40])


# ── Por forma ────────────────────────────────────────────────────────────────

def _tipo(valor) -> str:
    if valor is None:
        return "null"
    if isinstance(valor, bool):
        return "booleano"
    if isinstance(valor, (int, float)):
        return "número"         # 1 y 1.0 son el mismo número en JSON
    if isinstance(valor, str):
        return "texto"
    return "lista" if isinstance(valor, list) else "objeto"


def _unir(formas: list):
    """La forma que describe a todas: las claves de cualquiera y los tipos de todas."""
    objetos = [f for f in formas if isinstance(f, dict)]
    listas = [f for f in formas if isinstance(f, list)]
    sueltos = sorted({t for f in formas if isinstance(f, str) for t in f.split("|")})
    if objetos:
        unida = {clave: _unir([o[clave] for o in objetos if clave in o])
                 for clave in sorted({c for o in objetos for c in o} - {ADEMAS})}
        sueltos = sorted(set(sueltos) | {t for o in objetos for t in o.get(ADEMAS, "").split("|") if t})
        if listas:
            sueltos = sorted(set(sueltos) | {"lista"})
        if sueltos:
            unida[ADEMAS] = "|".join(sueltos)
        return unida
    if listas:
        elementos = [e for lista in listas for e in lista]
        unida = [_unir(elementos)] if elementos else []
        # Una lista que también puede venir en null u otro tipo: no pasa en esta API.
        assert not sueltos or sueltos == ["null"], f"lista mezclada con {sueltos}"
        return unida
    return "|".join(sueltos)


def forma(valor, opacos: frozenset = frozenset(), clave: str | None = None):
    """La forma de un valor de JSON: claves y tipos, sin los valores.

    Un diccionario cuyas claves son todas números (ids) cuenta como un mapa: se
    guarda la forma común de sus valores bajo `POR_ID`. Las claves de `opacos` no se
    abren: son JSON libre (`params_r`) o mapas indexados por nombre (`redes`).
    """
    if clave in opacos:
        return _tipo(valor)
    if isinstance(valor, dict):
        if valor and all(str(k).lstrip("-").isdigit() for k in valor):
            return {POR_ID: _unir([forma(v, opacos) for v in valor.values()])}
        return {k: forma(v, opacos, k) for k, v in sorted(valor.items())}
    if isinstance(valor, list):
        return [_unir([forma(v, opacos) for v in valor])] if valor else []
    return _tipo(valor)


def diferencias_de_forma(esperada, actual, ruta="") -> list[str]:
    """Dónde la forma actual se aparta de la de referencia.

    `null` y las listas vacías no dicen nada del tipo, así que no cuentan: un campo
    que en la referencia era texto y ahora viene en null no es una diferencia (y al
    revés tampoco). Sí lo es un texto que pasa a número, o una clave que cambia.
    """
    if isinstance(esperada, list) or isinstance(actual, list):
        if not (isinstance(esperada, list) and isinstance(actual, list)):
            if esperada in ("null", []) or actual in ("null", []):
                return []
            return [f"{ruta}: era {_resumen(esperada)} y es {_resumen(actual)}"]
        return diferencias_de_forma(esperada[0], actual[0], f"{ruta}[]") if esperada and actual else []
    if isinstance(esperada, dict) and isinstance(actual, dict):
        difs = []
        for clave in sorted((set(esperada) | set(actual)) - {ADEMAS}):
            if clave not in actual:
                difs.append(f"{ruta}.{clave}: ya no está")
            elif clave not in esperada:
                difs.append(f"{ruta}.{clave}: es nueva")
            else:
                difs += diferencias_de_forma(esperada[clave], actual[clave], f"{ruta}.{clave}")
        return difs
    if isinstance(esperada, dict) or isinstance(actual, dict):
        suelto = actual if isinstance(esperada, dict) else esperada
        return [] if suelto == "null" else [f"{ruta}: era {_resumen(esperada)} y es {_resumen(actual)}"]
    antes, ahora = set(esperada.split("|")) - {"null"}, set(actual.split("|")) - {"null"}
    if antes and ahora and not ahora <= antes:
        return [f"{ruta}: era {esperada} y es {actual}"]
    return []


def _resumen(f) -> str:
    return "objeto" if isinstance(f, dict) else "lista" if isinstance(f, list) else f


def comparar_forma(nombre: str, valor, opacos=()) -> None:
    actual = forma(como_json(valor), frozenset(opacos))
    if ACTUALIZAR:
        _guardar(nombre, actual)
        return
    difs = diferencias_de_forma(_leer(nombre), actual)
    assert not difs, f"La forma de {nombre} cambió en {len(difs)} lugar(es):\n" + "\n".join(difs[:40])
