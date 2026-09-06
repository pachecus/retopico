"""
Cliente de GameOver Uruguay: HTTP, parseo y fechas.

Se usan las dos vistas del foro, cada una para lo que sirve.

El **catálogo** sale de la vista normal (`forumdisplay.php`), que informa
creación, respuestas y último mensaje de 200 hilos por request. El catálogo del
`archive` da sólo id y título: sin metadatos no hay con qué armar
`external_rev_t`, ningún hilo se puede saltear y cada corrida reabre los ~12.300
hilos del sitio. Con ellos se abren los ~8% que pueden tener algo en la ventana.

Los **mensajes** salen del `archive`, que es más limpio para el corpus: 250 posts
por página, fechas absolutas incluso las de hoy, y sin las citas —que la vista
normal repite dentro de cada respuesta y meterían texto duplicado.

Todo lo que sabe de HTTP y de HTML vive acá; `adaptador.py` no importa `requests`
ni `bs4`.
"""

import re
import time
from datetime import datetime, timedelta, timezone
from typing import Iterator, NamedTuple
from urllib.parse import quote

import requests
from bs4 import BeautifulSoup

BASE = "https://www.gameover.uy"
ARCHIVE = f"{BASE}/archive/index.php"

# El foro es chico y está detrás de Cloudflare. Es la pausa que usaba el scraper
# de `experimentation` y entra holgada en la franja: la primera pasada sobre un
# año son ~1.250 requests.
PAUSA_SEGUNDOS = 2.0
TIMEOUT_SEGUNDOS = 20
REINTENTOS_DE_RED = 3
TRANSITORIOS = {429, 500, 502, 503, 504}

# `daysprune=-1` trae los hilos viejos, que si no quedan podados; `pp` sube la
# página de 25 a 200; y el orden por fecha de creación es el único estable
# —`lastpost`, el default, se mueve mientras se camina y saltea hilos en silencio.
HILOS_POR_PAGINA = 200
CATALOGO = "{base}/forumdisplay.php?{n}&daysprune=-1&pp={pp}&sort=dateline&order=asc&page={p}"

# El foro muestra las fechas en GMT-3 y Uruguay no tiene horario de verano desde
# 2015, así que el offset fijo es exacto. Mismo criterio que `crud._OFFSET_UY`.
OFFSET_FORO = timedelta(hours=3)

_ABSOLUTA = re.compile(
    r"(\d{1,2})-(\d{1,2})-(\d{4})[,\s ]+(\d{1,2}):(\d{2})\s*([AaPp])\.?[Mm]\.?")
_RELATIVA = re.compile(
    r"\b(Hoy|Ayer)\b[,\s ]+(\d{1,2}):(\d{2})\s*([AaPp])\.?[Mm]\.?")
_ENTERO = re.compile(r"(\d[\d.,]*)")
_ID_FORO = re.compile(r"f?-?(\d+)")


class ErrorDeFuente(Exception):
    """La fuente falló de una forma que no es «esto no existe».

    Separada del cuerpo vacío a propósito: el `archive` contesta 200 con 0 bytes
    tanto para un id inexistente como para una página fuera de rango, y eso es
    un final legítimo, no una falla.
    """


class HiloListado(NamedTuple):
    """Un hilo tal como lo describe el catálogo, sin abrirlo.

    `creado` y `ultimo` son lo que después evita abrirlo: un hilo cuyo último
    mensaje es anterior a la ventana no puede tener nada adentro, y uno creado
    después tampoco.
    """
    id: str
    titulo: str
    creado: datetime
    ultimo: datetime
    respuestas: int


def numero_de_foro(external_id: str) -> str | None:
    """El número del foro a partir de lo que haya en `external_id_f`.

    Acepta `76` y `f-76` porque lo escribe una persona en «Corpus y foros».
    """
    m = _ID_FORO.fullmatch((external_id or "").strip().lower())
    return m.group(1) if m else None


def _a_utc(anio: int, mes: int, dia: int, hora12: int, minuto: int,
           meridiano: str) -> datetime:
    """Una fecha del foro, en UTC y sin huso, que es la convención de `date_m`.

    El 12 horario se convierte a mano en vez de con `%p`: ese formato depende de
    `LC_TIME`, y un contenedor con otra locale haría que todos los PM entren
    doce horas corridos sin que nada falle.
    """
    hora = hora12 % 12 + (12 if meridiano.upper() == "P" else 0)
    return datetime(anio, mes, dia, hora, minuto) + OFFSET_FORO


def fecha(texto: str, ahora_foro: datetime | None = None) -> datetime | None:
    """La fecha de un `div.date`, de un «Iniciado por» o de un último mensaje.

    El `archive` siempre da fechas absolutas —verificado contra posts del mismo
    día—, pero la vista normal escribe `Hoy` y `Ayer`, y de ahí sale la mitad de
    `external_rev_t`. Sin resolverlas, la misma revisión cambiaría sola de un día
    para el otro y el hilo se reabriría sin que nadie haya publicado nada.
    """
    if m := _ABSOLUTA.search(texto):
        dia, mes, anio, hora, minuto, meridiano = m.groups()
        try:
            return _a_utc(int(anio), int(mes), int(dia), int(hora), int(minuto),
                          meridiano)
        except ValueError:
            return None

    if m := _RELATIVA.search(texto):
        cual, hora, minuto, meridiano = m.groups()
        hoy = (ahora_foro or _ahora_foro()).date()
        dia = hoy if cual == "Hoy" else hoy - timedelta(days=1)
        return _a_utc(dia.year, dia.month, dia.day, int(hora), int(minuto),
                      meridiano)

    return None


def _ahora_foro() -> datetime:
    """La hora del foro. Se calcula desde UTC y no con `datetime.now()` para no
    depender del `TZ` del contenedor."""
    return datetime.now(timezone.utc).replace(tzinfo=None) - OFFSET_FORO


def _entero(texto: str) -> int | None:
    """El primer número de un texto, tolerando el separador de miles."""
    m = _ENTERO.search(texto or "")
    return int(re.sub(r"[.,]", "", m.group(1))) if m else None


def recomponer(texto: str) -> str:
    """Rearma los pares sustitutos que deja el parseo de entidades numéricas.

    El foro es ISO-8859-1, así que un emoji no viaja como carácter sino como dos
    entidades separadas —`&#55357;&#56842;`—, las dos mitades de un par UTF-16.
    El parser convierte cada una por su lado y quedan sustitutos sueltos, que
    **no se pueden codificar a UTF-8**: al insertar, pymysql corta con
    `UnicodeEncodeError`, y como eso pasa dentro de `guardar` se lleva puesta la
    corrida entera. Ya cerró un job en ERROR.

    Recombinarlos recupera el carácter real, y `message_m` es utf8mb4, así que
    entra sin pérdida.
    """
    if not any("\ud800" <= c <= "\udfff" for c in texto):
        return texto
    try:
        return texto.encode("utf-16", "surrogatepass").decode("utf-16")
    except UnicodeDecodeError:
        # Un sustituto sin su otra mitad no representa ningún carácter: se cae.
        return "".join(c for c in texto if not ("\ud800" <= c <= "\udfff"))


def _texto(nodo) -> str:
    """El texto de un nodo con los espacios duros y los saltos normalizados."""
    crudo = nodo.get_text(" ", strip=True).replace(" ", " ")
    return re.sub(r"\s+", " ", recomponer(crudo))


def _sanear_location(r, *args, **kwargs):
    """Percent-encodea el `Location` antes de que `requests` lo siga.

    `forumdisplay.php?19` redirige a la URL canónica con el nombre del foro
    adentro, y vBulletin lo manda **crudo en latin-1**: `Emulaci\\xf3n`. Requests
    hace `to_native_string(location, "utf8")` y revienta con `UnicodeDecodeError`
    antes de llegar a la página — con `allow_redirects=False` también, porque
    calcula el salto igual.

    Son 4 de los 32 subforos: Emulación, Ayuda técnica, Música y Fotografía.
    Ninguna forma de la URL evita el redirect, así que se arregla la cabecera.
    Va como hook de respuesta porque ésos corren antes de resolver el salto.
    """
    loc = r.headers.get("Location")
    if loc and not loc.isascii():
        r.headers["Location"] = "".join(
            c if c.isascii() else quote(c.encode("latin-1")) for c in loc)
    return r


class ClienteGameOver:
    """Una sesión contra el foro, con pausa de cortesía y reintentos."""

    def __init__(self, log, pausa: float = PAUSA_SEGUNDOS):
        self._log = log
        self._pausa = pausa
        self._ultimo_pedido = 0.0
        self._pedidos = 0
        self._paginas_catalogo = 0
        self._ses = requests.Session()
        self._ses.headers.update({
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"),
            "Accept-Language": "es-UY,es;q=0.9",
        })
        self._ses.hooks["response"].append(_sanear_location)
        # El catálogo de un foro se pide en `foro()` para resolver el nombre y se
        # vuelve a necesitar entero en `paginas_del_catalogo()`. Una sola ranura
        # alcanza: el esqueleto resuelve y recorre un foro por vez.
        self._cache: tuple[str, BeautifulSoup] | None = None

    @property
    def pedidos(self) -> int:
        return self._pedidos

    @property
    def paginas_catalogo(self) -> int:
        return self._paginas_catalogo

    # ── HTTP ─────────────────────────────────────────────────────────────────

    def _esperar(self) -> None:
        resto = self._pausa - (time.monotonic() - self._ultimo_pedido)
        if resto > 0:
            time.sleep(resto)

    def _pedir(self, url: str) -> BeautifulSoup | None:
        """El HTML de una página, o `None` si la fuente devolvió cuerpo vacío.

        El cuerpo vacío no es un error: es como el `archive` dice que un id no
        existe o que una página quedó fuera de rango.

        La decodificación la resuelve `requests` con el `charset=ISO-8859-1` que
        el foro declara en el header.
        """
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
                self._demorar("reintento_http", intentos, url, codigo=r.status_code)
                continue
            if r.status_code != 200:
                raise ErrorDeFuente(f"HTTP {r.status_code} en {url}")
            if not r.text.strip():
                return None
            return BeautifulSoup(r.text, "html.parser")

    def _demorar(self, evento: str, intento: int, url: str, **contexto) -> None:
        espera = 5 * intento
        self._log.warning(evento, intento=intento, espera=espera, url=url,
                          **contexto)
        time.sleep(espera)

    # ── Catálogo, desde la vista normal ──────────────────────────────────────

    def _catalogo(self, n: str, pagina: int) -> BeautifulSoup | None:
        if self._cache and self._cache[0] == n and pagina == 1:
            return self._cache[1]
        soup = self._pedir(CATALOGO.format(base=BASE, n=n, pp=HILOS_POR_PAGINA,
                                           p=pagina))
        self._paginas_catalogo += 1
        if pagina == 1:
            self._cache = (n, soup) if soup is not None else None
        return soup

    def foro(self, n: str) -> str | None:
        """El nombre actual del foro, o `None` si no existe.

        Un id inválido devuelve la portada del foro con 200, así que no alcanza
        con el código: lo que distingue una página de foro real es el
        `span.forumtitle` del encabezado, que de paso trae el nombre limpio.
        """
        soup = self._catalogo(n, 1)
        if soup is None:
            return None
        titulo = soup.select_one("#pagetitle span.forumtitle")
        return _texto(titulo)[:200] if titulo else None

    def paginas_del_catalogo(self, n: str) -> Iterator[list[HiloListado]]:
        """El catálogo de un foro, de a 200 hilos.

        Corta cuando una página no aporta ningún hilo nuevo, sin leer el total
        declarado. Sirve para las dos formas en que la vista normal termina una
        paginación —devolver vacío o repetir la última página— y para los hilos
        adheridos, que se repiten en todas.
        """
        vistos: set[str] = set()
        pagina = 1
        while True:
            soup = self._catalogo(n, pagina)
            if soup is None:
                return

            lote = [h for h in self._listados(soup) if h.id not in vistos]
            if not lote:
                return
            vistos.update(h.id for h in lote)
            yield lote
            pagina += 1

    def _listados(self, soup: BeautifulSoup) -> list[HiloListado]:
        ahora = _ahora_foro()
        salida = []
        for bit in soup.select("li.threadbit[id^=thread_]"):
            hilo = self._listado(bit, ahora)
            if hilo is not None:
                salida.append(hilo)
        return salida

    def _listado(self, bit, ahora: datetime) -> HiloListado | None:
        """Un `threadbit` a `HiloListado`, o `None` si le falta algo.

        Se descarta el hilo entero si no están las dos fechas o el conteo: sin
        ellos no hay revisión con la que saltearlo después ni forma de saber si
        puede tener mensajes en la ventana, y abrirlo a ciegas todas las noches
        es peor que dejarlo afuera y que se vea en el log.
        """
        titulo = bit.select_one("a.title")
        iniciado = bit.select_one(".author span.label")
        respuestas = bit.select_one("ul.threadstats li")
        ultimo = bit.select("dl.threadlastpost dd")
        if not (titulo and iniciado and respuestas and ultimo):
            return None

        creado = fecha(_texto(iniciado), ahora)
        visto = fecha(_texto(ultimo[-1]), ahora)
        cuenta = _entero(_texto(respuestas))
        if creado is None or visto is None or cuenta is None:
            return None

        return HiloListado(
            id=bit["id"].split("_")[-1],
            titulo=_texto(titulo)[:200] or bit["id"],
            creado=creado,
            ultimo=visto,
            respuestas=cuenta,
        )

    # ── Mensajes, desde el archive ───────────────────────────────────────────

    def pagina_de_hilo(self, t: str, pagina: int) -> BeautifulSoup | None:
        return self._pedir(f"{ARCHIVE}/t-{t}-p-{pagina}.html")

    @staticmethod
    def ultima_pagina(soup: BeautifulSoup, t: str) -> int:
        """Cuántas páginas tiene el hilo, según su bloque de paginación.

        Se lee de la página 1 en vez de caminar hasta encontrar una vacía: los
        hilos de una sola página son la mayoría, y esa request de más serían
        ~12.000 por pasada.
        """
        paginas = [
            int(m.group(1))
            for a in soup.select("#pagenumbers a")
            if (m := re.search(rf"t-{t}-p-(\d+)", a.get("href", "")))
        ]
        return max(paginas, default=1)

    @staticmethod
    def posts(soup: BeautifulSoup) -> tuple[list[tuple[str, datetime]], int]:
        """`(posts de la página, cuántas fechas no se pudieron leer)`.

        Los ilegibles se cuentan y no se descartan en silencio: quien llama marca
        el hilo incompleto. Un hilo que se reintenta cuesta una request; un
        mensaje que se pierde no se nota nunca.

        El texto se saca con `get_text("\\n")` y no con `.text`, que pega los
        renglones y produce `"Hola.La idea es compartir"`.
        """
        salida, fallos = [], 0
        for post in soup.select("div.post"):
            cuando = post.select_one("div.posttop div.date")
            cuerpo = post.select_one("div.posttext")
            if cuerpo is None:
                continue
            momento = fecha(cuando.get_text(" ", strip=True)) if cuando else None
            if momento is None:
                fallos += 1
                continue
            salida.append((recomponer(cuerpo.get_text("\n").strip()), momento))
        return salida, fallos
