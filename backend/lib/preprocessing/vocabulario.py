"""Vocabulario que sobrevive a un pipeline: qué tokens quedan en el texto ya
procesado y cuáles tienen pinta de ruido que todavía no se filtra.

No transforma nada ni es un paso: es una herramienta para decidir qué agregar
a las listas de `hardware/` o a los pasos. Igual que el resto del paquete, no
sabe de la base: recibe textos ya procesados (lo que devuelve `apply`, o
`clean_message_mv`) y la lista resuelta de pasos del pipeline. Quien lee la
base es `orchestrators/processing/analizar_vocabulario.py`.

Las categorías son heurísticas para ordenar la revisión, no un veredicto: en
"frecuente" o "sin_tilde" hay palabras que está bien que queden.
"""

import re
import unicodedata
from collections import Counter
from dataclasses import dataclass, field
from typing import Iterable

from .steps.delete_stopwords import _load_stopwords
from .steps.expand_slang import _load_slang_dict

# En orden de prioridad: un token queda en la primera categoría que le calza
# ("ja" es una risa, no un token corto).
CATEGORIAS = {
    "en_lista": "está en una lista de stopwords o jergas del propio pipeline (debería ser 0)",
    "etiqueta": "etiqueta de clean_noise (etq_fecha, etq_hora, etq_num)",
    "emoji": "emoji como token (emoji_...)",
    "numero": "tiene dígitos",
    "simbolo": "tiene caracteres que no son letras ni números (símbolos, invisibles)",
    "risa": "risa (jajaja, jeje, xd)",
    "alargamiento": "una letra repetida 3 veces o más (noooo, ahhh)",
    "corto": "1 o 2 caracteres",
    "mayuscula": "con mayúscula en un pipeline que pasa a minúsculas",
    "sin_tilde": "la misma palabra con tilde también está en el vocabulario",
    "frecuente": "aparece en muchos mensajes: candidata a stopword",
    "otro": "sin ninguna señal de ruido",
}

_VOCALES = "aeiouáéíóú"
_RISA_RE = re.compile(
    rf"(?:[{_VOCALES}]?(?:j+[{_VOCALES}]+){{2,}}j*"  # jaja, jajaj, ajajaja, jejeje
    rf"|(?:h+[{_VOCALES}]+){{2,}}h*"                 # haha, hehe
    r"|j[aei]|xd+|(?:js){2,}j?|lo+l+)"               # ja, xd, jsjs, lol
)
_ALARGAMIENTO_RE = re.compile(r"([^\W\d_])\1{2,}")

# Un token sólo es "sin_tilde" si la versión con tilde tiene al menos esta
# fracción de sus ocurrencias. Sin el piso, "seguir" (456) quedaba marcada
# porque alguien escribió "seguír" una vez; con 0.2 esos casos quedan afuera y
# siguen entrando los duplicados reales ("pais"/"país", "papa"/"papá").
_PISO_GEMELA_CON_TILDE = 0.2

# Largo máximo del mensaje de ejemplo que se guarda por token.
_LARGO_EJEMPLO = 100


@dataclass
class Conteo:
    """Lo que se acumula al recorrer los textos. `en_mensajes` cuenta en
    cuántos mensajes aparece cada token (no cuántas veces): es lo que
    distingue una palabra repartida por todo el corpus de una repetida mil
    veces en un solo hilo. `vacios` son los mensajes que el pipeline dejó sin
    ningún token (cuentan en `mensajes`)."""
    mensajes: int = 0
    vacios: int = 0
    ocurrencias: Counter = field(default_factory=Counter)
    en_mensajes: Counter = field(default_factory=Counter)
    ejemplo: dict[str, str] = field(default_factory=dict)


def contar(textos: Iterable[str], conteo: Conteo | None = None) -> Conteo:
    """Suma `textos` a `conteo` (o a uno nuevo) y lo devuelve, para poder
    llamarla una vez por lote sin tener todo el corpus en memoria.

    Separa por espacios y no con `\\w+` como los pasos: acá interesa ver el
    token tal cual quedó, con sus símbolos, que es como lo va a recibir un
    modelo de bolsa de palabras.
    """
    conteo = conteo or Conteo()
    for texto in textos:
        tokens = texto.split()
        conteo.mensajes += 1
        conteo.vacios += not tokens
        conteo.ocurrencias.update(tokens)
        conteo.en_mensajes.update(set(tokens))
        for token in tokens:
            if token not in conteo.ejemplo:
                conteo.ejemplo[token] = texto[:_LARGO_EJEMPLO]
    return conteo


def listas_del_pipeline(pasos: list[tuple[str, dict]]) -> frozenset[str]:
    """Todo lo que los pasos de `pasos` deberían haber sacado o reemplazado:
    las stopwords de cada `delete_stopwords` y las jergas de cada
    `expand_slang`. Un token del vocabulario final que esté acá indica un
    problema de orden (un paso posterior lo volvió a generar)."""
    palabras: set[str] = set()
    for modulo, params in pasos:
        if modulo == "delete_stopwords":
            palabras |= _load_stopwords(params["archivo"])
        elif modulo == "expand_slang":
            palabras |= set(_load_slang_dict(params["archivo"]))
    return frozenset(palabras)


def pasa_a_minusculas(pasos: list[tuple[str, dict]]) -> bool:
    """Si algún `clean_noise` del pipeline pasa el texto a minúsculas. Sólo
    ahí una mayúscula es sospechosa (la repone `simplemma` en nombres
    propios); en un pipeline de embeddings es lo esperado."""
    return any(
        modulo == "clean_noise" and params.get("minusculas") for modulo, params in pasos
    )


def _sin_tilde(palabra: str) -> str:
    # Mismo criterio que la receta de `spanish_redes.txt` (ver README):
    # saca las tildes pero conserva la ñ.
    sin = "".join(
        c for c in unicodedata.normalize("NFD", palabra)
        if unicodedata.category(c) != "Mn" or c == "̃"
    )
    return unicodedata.normalize("NFC", sin)


def _categoria_por_forma(token: str, listas: frozenset[str], espera_minusculas: bool) -> str | None:
    """Categorías que se deciden mirando sólo el token. Las otras
    ("sin_tilde", "frecuente") necesitan el vocabulario entero."""
    minuscula = token.lower()
    if minuscula in listas:
        return "en_lista"
    if minuscula.startswith("etq_"):
        return "etiqueta"
    if minuscula.startswith("emoji_"):
        return "emoji"
    if any(c.isnumeric() for c in token):
        return "numero"
    if not token.isalnum():
        return "simbolo"
    if _RISA_RE.fullmatch(minuscula):
        return "risa"
    if _ALARGAMIENTO_RE.search(minuscula):
        return "alargamiento"
    if len(token) <= 2:
        return "corto"
    if espera_minusculas and token != minuscula:
        return "mayuscula"
    return None


def clasificar(
    conteo: Conteo,
    listas: frozenset[str] = frozenset(),
    espera_minusculas: bool = False,
    umbral_frecuente: float = 0.01,
) -> list[dict]:
    """Una fila por token, de más a menos ocurrencias, con su categoría.

    `umbral_frecuente` es la fracción de mensajes a partir de la cual un token
    sin otra señal de ruido se marca como candidato a stopword.

    `gemela` es la forma con la que el token se está repartiendo el conteo:
    la versión con tilde ("pais" -> "país") o en minúsculas ("Uruguay" ->
    "uruguay"), si existe en el vocabulario. `caracteres` trae los códigos de
    lo que no es letra ni número, porque varios no se ven (U+200B).
    """
    # Para cada forma sin tilde, la variante con tilde más frecuente.
    con_tilde: dict[str, str] = {}
    for token, _ in conteo.ocurrencias.most_common():
        base = _sin_tilde(token)
        if base != token:
            con_tilde.setdefault(base, token)

    filas = []
    for token, ocurrencias in conteo.ocurrencias.most_common():
        en_mensajes = conteo.en_mensajes[token]
        fraccion = en_mensajes / conteo.mensajes
        categoria = _categoria_por_forma(token, listas, espera_minusculas)
        gemela = ""
        acentuada = con_tilde.get(token)

        if categoria == "mayuscula" and token.lower() in conteo.ocurrencias:
            gemela = token.lower()
        elif categoria is None and acentuada and (
            conteo.ocurrencias[acentuada] >= _PISO_GEMELA_CON_TILDE * ocurrencias
        ):
            categoria, gemela = "sin_tilde", acentuada
        elif categoria is None:
            categoria = "frecuente" if fraccion >= umbral_frecuente else "otro"

        filas.append({
            "token": token,
            "categoria": categoria,
            "ocurrencias": ocurrencias,
            "mensajes": en_mensajes,
            "pct_mensajes": round(100 * fraccion, 3),
            "gemela": gemela,
            "caracteres": " ".join(
                f"U+{ord(c):04X}" for c in token if not c.isalnum()
            ) if categoria == "simbolo" else "",
            "ejemplo": conteo.ejemplo[token],
        })
    return filas


def resumen_por_categoria(filas: list[dict], top: int = 8) -> list[dict]:
    """Totales por categoría, en el orden de `CATEGORIAS`: cuántos tokens
    distintos (`tipos`), cuántas ocurrencias suman y los `top` más frecuentes.
    Espera `filas` como las devuelve `clasificar` (ya ordenadas)."""
    resumen = {
        categoria: {"categoria": categoria, "tipos": 0, "ocurrencias": 0, "top": []}
        for categoria in CATEGORIAS
    }
    for fila in filas:
        grupo = resumen[fila["categoria"]]
        grupo["tipos"] += 1
        grupo["ocurrencias"] += fila["ocurrencias"]
        if len(grupo["top"]) < top:
            grupo["top"].append(fila["token"])
    return list(resumen.values())
