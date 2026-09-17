"""
Cliente de ForoBolso (NodeBB): HTTP, JSON y limpieza del contenido.

`adaptador.py` no importa `requests` ni `bs4`.
"""

import html
import re
import time
from datetime import datetime, timezone
from typing import Iterator, NamedTuple

import requests
from bs4 import BeautifulSoup

BASE = "https://forobolso.uy/foro"

# Fijo: `postsPerPage` como parámetro se ignora.
POSTS_POR_PAGINA = 20

PAUSA_SEGUNDOS = 0.5
TIMEOUT_SEGUNDOS = 25
REINTENTOS_DE_RED = 4

# El sitio tira 502 seguido y sin relación con la tasa, así que acá los
# reintentos son más y la espera más corta que en las otras redes.
TRANSITORIOS = {429, 500, 502, 503, 504}

_ID_CATEGORIA = re.compile(r"(?:category-|c-|cid=)?(\d+)")

# Sólo estos cortan renglón. Con un separador uniforme lo inline se parte, y una
# mención termina escrita en tres líneas.
_BLOQUES = ("p", "div", "li", "ul", "ol", "h1", "h2", "h3", "h4", "h5", "h6",
            "blockquote", "pre", "tr", "table")

# NodeBB escribe la atribución de una cita en el párrafo de arriba.
_ATRIBUCION = re.compile(r"\bdijo en\b|\bsaid in\b")


class ErrorDeFuente(Exception):
    """La fuente falló de una forma que no es «esto no existe»."""


class HiloListado(NamedTuple):
    """Un hilo tal como lo describe el catálogo, sin abrirlo."""
    id: str
    titulo: str
    posts: int
    creado: datetime | None
    ultimo: datetime | None


def numero_de_categoria(external_id: str) -> str | None:
    """Acepta `25`, `c-25` y `cid=25`: lo escribe una persona en «Corpus y foros»."""
    m = _ID_CATEGORIA.fullmatch((external_id or "").strip().lower())
    return m.group(1) if m else None


def momento(epoch_ms) -> datetime | None:
    """En UTC y sin huso, la convención de `date_m`.

    Truncado a segundos a propósito: `date_m` no guarda fracción, y un mensaje
    releído con milisegundos entraría como copia nueva en cada corrida.
    """
    try:
        return datetime.fromtimestamp(int(epoch_ms) // 1000, timezone.utc
                                      ).replace(tzinfo=None)
    except (TypeError, ValueError, OSError, OverflowError):
        return None


def _texto_plano(valor) -> str:
    """Los títulos y nombres vienen escapados: `Taller De Iconos &#x2F; Proyecto`."""
    return re.sub(r"\s+", " ", html.unescape(valor or "")).strip()


def recomponer(texto: str) -> str:
    """Rearma pares sustitutos UTF-16 sueltos, como en GameOver.

    Acá no se vio ninguno, pero uno solo cierra el job en ERROR.
    """
    if not any("\ud800" <= c <= "\udfff" for c in texto):
        return texto
    try:
        return texto.encode("utf-16", "surrogatepass").decode("utf-16")
    except UnicodeDecodeError:
        return "".join(c for c in texto if not ("\ud800" <= c <= "\udfff"))


def _es_atribucion(parrafo) -> bool:
    """Si este párrafo es el «@Fulano dijo en Tal hilo:» de la cita que sigue.

    Pide la frase **y** el enlace: con el enlace solo se borra el texto de quien
    enlazó un post y después citó, y con la frase sola no alcanza porque el
    enlace al hilo citado a veces viene como texto pelado.
    """
    if parrafo is None or parrafo.name != "p":
        return False
    if not _ATRIBUCION.search(parrafo.get_text(" ", strip=True)):
        return False
    return bool(parrafo.find(
        "a", href=lambda h: h and ("/post/" in h or "/user/" in h)))


def limpiar(contenido: str) -> str:
    """El texto que escribió la persona, sin lo que copió de otra.

    Poda las citas con su atribución —un tercio de los mensajes trae una— para
    que el modelo no cuente dos veces lo mismo. Los tweets embebidos también son
    `blockquote` y no tienen texto propio: el mensaje queda vacío y quien llama
    lo descarta.
    """
    sopa = BeautifulSoup(contenido or "", "html.parser")

    for cita in sopa.find_all("blockquote"):
        if cita.find_parent("blockquote") is not None:
            continue
        anterior = cita.find_previous_sibling()
        if _es_atribucion(anterior):
            anterior.decompose()
        cita.decompose()

    for salto in sopa.find_all("br"):
        salto.replace_with("\n")
    for bloque in sopa.find_all(_BLOQUES):
        bloque.append("\n")

    texto = recomponer(sopa.get_text(""))
    texto = re.sub(r"[ \t\u00a0]+", " ", texto)
    texto = re.sub(r" *\n *", "\n", texto)
    return re.sub(r"\n{3,}", "\n\n", texto).strip()


class ClienteForoBolso:
    """Una sesión contra la API, con pausa de cortesía y reintentos."""

    def __init__(self, log, pausa: float = PAUSA_SEGUNDOS):
        self._log = log
        self._pausa = pausa
        self._ultimo_pedido = 0.0
        self._pedidos = 0
        self._paginas_catalogo = 0
        self._reintentos = 0
        self._ses = requests.Session()
        self._ses.headers.update({
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"),
            "Accept": "application/json",
            "Accept-Language": "es-UY,es;q=0.9",
        })
        # `categoria()` ya pidió la página 1 que `paginas_del_catalogo()` usa.
        self._cache: tuple[str, dict] | None = None

    @property
    def pedidos(self) -> int:
        return self._pedidos

    @property
    def paginas_catalogo(self) -> int:
        return self._paginas_catalogo

    @property
    def reintentos(self) -> int:
        return self._reintentos

    # ── HTTP ─────────────────────────────────────────────────────────────────

    def _esperar(self) -> None:
        resto = self._pausa - (time.monotonic() - self._ultimo_pedido)
        if resto > 0:
            time.sleep(resto)

    def _pedir(self, ruta: str) -> dict | None:
        """El JSON, o `None` si eso no existe o no se puede ver sin cuenta.

        El 401 va con el 404 y no como error: lo contestan cuatro categorías
        enteras y los hilos borrados, y no hay cuenta que los abra.
        """
        url = f"{BASE}{ruta}"
        intentos = 0
        while True:
            self._esperar()
            try:
                r = self._ses.get(url, timeout=TIMEOUT_SEGUNDOS)
            except OSError as e:
                intentos += 1
                if intentos > REINTENTOS_DE_RED:
                    raise ErrorDeFuente(f"{e} en {url}") from e
                self._demorar("reintento_red", intentos, url, error=str(e))
                continue
            finally:
                self._ultimo_pedido = time.monotonic()

            self._pedidos += 1
            if r.status_code in TRANSITORIOS and intentos < REINTENTOS_DE_RED:
                intentos += 1
                self._demorar("reintento_http", intentos, url,
                              codigo=r.status_code)
                continue
            if r.status_code in (401, 404):
                return None
            if r.status_code != 200:
                raise ErrorDeFuente(f"HTTP {r.status_code} en {url}")
            try:
                return r.json()
            except ValueError as e:
                raise ErrorDeFuente(f"respuesta ilegible en {url}") from e

    def _demorar(self, evento: str, intento: int, url: str, **contexto) -> None:
        self._reintentos += 1
        espera = 2 * intento
        self._log.warning(evento, intento=intento, espera=espera, url=url,
                          **contexto)
        time.sleep(espera)

    # ── Catálogo ─────────────────────────────────────────────────────────────

    def _catalogo(self, n: str, pagina: int) -> dict | None:
        if self._cache and self._cache[0] == n and pagina == 1:
            return self._cache[1]
        datos = self._pedir(f"/api/category/{n}?page={pagina}")
        self._paginas_catalogo += 1
        if pagina == 1:
            self._cache = (n, datos) if datos is not None else None
        return datos

    def categoria(self, n: str) -> str | None:
        """El nombre de la categoría, o `None` si no existe ni se puede ver."""
        datos = self._catalogo(n, 1)
        if datos is None:
            return None
        return _texto_plano(datos.get("name"))[:200] or None

    def paginas_del_catalogo(self, n: str) -> Iterator[list[HiloListado]]:
        """El catálogo de una categoría, de a 20 hilos.

        Va ordenado por última respuesta, así que un hilo que recibe un mensaje
        mientras se camina salta hacia atrás y puede repetirse. El esqueleto ya
        descarta los repetidos; el que se saltea entra en la corrida siguiente.
        """
        pagina = 1
        while True:
            datos = self._catalogo(n, pagina)
            if datos is None:
                return

            lote = [h for h in
                    (self._listado(t) for t in datos.get("topics") or [])
                    if h is not None]
            if lote:
                yield lote

            total = (datos.get("pagination") or {}).get("pageCount") or 1
            if pagina >= total:
                return
            pagina += 1

    @staticmethod
    def _listado(topic: dict) -> HiloListado | None:
        """Una fila del catálogo, o `None` si el hilo no sirve.

        Los borrados se filtran acá: vienen con el título sin resolver
        —`[[topic:topic-is-deleted]]`— y entrarían a `thread` con ese nombre.
        """
        tid = topic.get("tid")
        if tid is None or topic.get("deleted"):
            return None

        titulo = _texto_plano(topic.get("title"))[:200]
        return HiloListado(
            id=str(tid),
            titulo=titulo or f"hilo {tid}",
            posts=int(topic.get("postcount") or 0),
            creado=momento(topic.get("timestamp")),
            ultimo=momento(topic.get("lastposttime")),
        )

    # ── Mensajes ─────────────────────────────────────────────────────────────

    def pagina_de_hilo(self, t: str, pagina: int) -> dict | None:
        """Una página de un hilo, o `None` si no existe o no se puede ver."""
        return self._pedir(f"/api/topic/{t}?page={pagina}")

    @staticmethod
    def ultima_pagina(postcount: int) -> int:
        """`pageCount` es exactamente esto, verificado contra el hilo más largo."""
        return max(1, -(-int(postcount or 0) // POSTS_POR_PAGINA))

    @staticmethod
    def fechas(datos: dict) -> list[datetime]:
        """Las fechas de la página, para ubicar la ventana."""
        return [f for f in (momento(p.get("timestamp"))
                            for p in datos.get("posts") or []) if f is not None]

    @staticmethod
    def posts(datos: dict) -> tuple[list[tuple[str, datetime]], int, int, int]:
        """`(posts, borrados, vacíos, sin fecha)`.

        Los tres descartes se cuentan en vez de irse en silencio, así la
        diferencia contra `postcount` queda explicada.
        """
        salida: list[tuple[str, datetime]] = []
        borrados = vacios = sin_fecha = 0

        for post in datos.get("posts") or []:
            if post.get("deleted"):
                borrados += 1
                continue
            cuando = momento(post.get("timestamp"))
            if cuando is None:
                sin_fecha += 1
                continue
            texto = limpiar(post.get("content"))
            if not texto:
                vacios += 1
                continue
            salida.append((texto, cuando))

        return salida, borrados, vacios, sin_fecha
