"""
Cliente de UruguayMilitaria (MyBB 1.8): HTTP, parseo y fechas.

El catálogo sale de la vista normal —20 hilos por request, con respuestas y
último mensaje—; el listado del `archive` da lo mismo sin las fechas, que son
media `external_rev_t`. Los mensajes salen del `archive`, 10 por página.

`adaptador.py` no importa `requests` ni `bs4`.
"""

import re
import time
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from typing import Iterator, NamedTuple

import requests
from bs4 import BeautifulSoup

BASE = "http://www.uruguaymilitaria.com/Foro"
ARCHIVE = f"{BASE}/archive/index.php"

PAUSA_SEGUNDOS = 2.0
TIMEOUT_SEGUNDOS = 20
REINTENTOS_DE_RED = 3
TRANSITORIOS = {429, 500, 502, 503, 504}

# `datecut=9999` trae los hilos viejos y `started` es el único orden que no se
# mueve mientras se camina. `perpage` se ignora: vienen siempre 20.
CATALOGO = ("{base}/forumdisplay.php?fid={n}&datecut=9999"
            "&sortby=started&order=asc&page={p}")

# Un fid inexistente contesta 200 con «Foro inválido»; el título es lo que los
# distingue.
PREFIJO_TITULO = "Foros de Uruguay Militaria - "

# Lo más viejo visto sin hora fue «9 horas»; `Ayer` ya la trae. Un día da margen.
TRAMO_SIN_HORA = timedelta(days=1)

_ABSOLUTA = re.compile(
    r"(\d{1,2})-(\d{1,2})-(\d{4}),?[\s\u00a0]+(\d{1,2}):(\d{2})\s*([AaPp])\.?[Mm]\.?")
_HOY_AYER = re.compile(
    r"\b(Hoy|Ayer)\b[,\s\u00a0]+(\d{1,2}):(\d{2})\s*([AaPp])\.?[Mm]\.?")
_SIN_HORA = re.compile(r"\b\d+\s+(?:minutos?|horas?)\b", re.IGNORECASE)
_ENTERO = re.compile(r"(\d[\d.,]*)")
_ID_FORO = re.compile(r"(?:forum-|f-|fid=)?(\d+)")


class ErrorDeFuente(Exception):
    """La fuente falló de una forma que no es «esto no existe»."""


class _Reciente:
    """Una fecha de las últimas horas, que la fuente escribe sin hora: «5 horas».

    No se le inventa un timestamp: mañana el mismo mensaje dice `Ayer, 03:30 AM`,
    y una resta que erró por un minuto entra como copia nueva, que el `Counter`
    de `insertar_mensajes` no distingue de dos personas.
    """

    def __repr__(self) -> str:
        return "RECIENTE"


RECIENTE = _Reciente()
Fecha = datetime | _Reciente


class Pagina(NamedTuple):
    """Una página y el momento en que el foro la armó, en UTC."""
    soup: BeautifulSoup
    ahora: datetime


class HiloListado(NamedTuple):
    """Un hilo tal como lo describe el catálogo, sin abrirlo."""
    id: str
    titulo: str
    respuestas: int
    ultimo: Fecha


def numero_de_foro(external_id: str) -> str | None:
    """Acepta `29`, `f-29` y `forum-29`: lo escribe una persona en «Corpus y foros»."""
    m = _ID_FORO.fullmatch((external_id or "").strip().lower())
    return m.group(1) if m else None


def _armar(anio: int, mes: int, dia: int, hora12: int, minuto: int,
           meridiano: str) -> datetime | None:
    """El 12 horario a mano y no con `%p`, que depende de `LC_TIME`."""
    hora = hora12 % 12 + (12 if meridiano.upper() == "P" else 0)
    try:
        return datetime(anio, mes, dia, hora, minuto)
    except ValueError:
        return None


def fecha(texto: str, ahora: datetime) -> Fecha | None:
    """Una fecha del foro, en UTC y sin huso como `date_m`.

    El foro fecha en UTC —coincide al minuto con el `pubDate` de su RSS— y
    escribe el mes primero. `Hoy` y `Ayer` son de ese mismo calendario.
    """
    if m := _ABSOLUTA.search(texto):
        mes, dia, anio, hora, minuto, meridiano = m.groups()
        return _armar(int(anio), int(mes), int(dia), int(hora), int(minuto),
                      meridiano)

    if m := _HOY_AYER.search(texto):
        cual, hora, minuto, meridiano = m.groups()
        dia = ahora.date() - timedelta(days=1 if cual == "Ayer" else 0)
        return _armar(dia.year, dia.month, dia.day, int(hora), int(minuto),
                      meridiano)

    if _SIN_HORA.search(texto):
        return RECIENTE
    return None


def _momento(r: requests.Response) -> datetime:
    """Con el reloj local en vez de este, un pedido a las 23:59:59 resolvería
    `Hoy` con el día siguiente."""
    try:
        return (parsedate_to_datetime(r.headers["Date"])
                .astimezone(timezone.utc).replace(tzinfo=None))
    except (KeyError, TypeError, ValueError):
        return datetime.now(timezone.utc).replace(tzinfo=None)


def _entero(texto: str) -> int | None:
    m = _ENTERO.search(texto or "")
    return int(re.sub(r"[.,]", "", m.group(1))) if m else None


def recomponer(texto: str) -> str:
    """Rearma pares sustitutos UTF-16 sueltos, como en GameOver.

    Acá no se vio ninguno, pero uno solo corta a pymysql dentro de `guardar` y
    cierra el job en ERROR.
    """
    if not any("\ud800" <= c <= "\udfff" for c in texto):
        return texto
    try:
        return texto.encode("utf-16", "surrogatepass").decode("utf-16")
    except UnicodeDecodeError:
        return "".join(c for c in texto if not ("\ud800" <= c <= "\udfff"))


def _texto(nodo) -> str:
    crudo = nodo.get_text(" ", strip=True).replace("\u00a0", " ")
    return re.sub(r"\s+", " ", recomponer(crudo))


class ClienteUruguayMilitaria:
    """Una sesión contra el foro, con pausa de cortesía y reintentos."""

    def __init__(self, log, pausa: float = PAUSA_SEGUNDOS):
        self._log = log
        self._pausa = pausa
        self._ultimo_pedido = 0.0
        self._pedidos = 0
        self._paginas_catalogo = 0
        # Por id y no un contador: la página que cierra el catálogo repite la 1.
        self._descartadas: set[str] = set()
        self._ses = requests.Session()
        self._ses.headers.update({
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"),
            "Accept-Language": "es-UY,es;q=0.9",
        })
        # `foro()` ya pidió la página 1 que `paginas_del_catalogo()` usa.
        self._cache: tuple[str, Pagina] | None = None

    @property
    def pedidos(self) -> int:
        return self._pedidos

    @property
    def paginas_catalogo(self) -> int:
        return self._paginas_catalogo

    @property
    def filas_descartadas(self) -> int:
        return len(self._descartadas)

    # ── HTTP ─────────────────────────────────────────────────────────────────

    def _esperar(self) -> None:
        resto = self._pausa - (time.monotonic() - self._ultimo_pedido)
        if resto > 0:
            time.sleep(resto)

    def _pedir(self, url: str) -> Pagina | None:
        """La página, o `None` si el foro contestó 404."""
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
            if r.status_code == 404:
                return None
            if r.status_code != 200:
                raise ErrorDeFuente(f"HTTP {r.status_code} en {url}")
            return Pagina(BeautifulSoup(r.text, "html.parser"), _momento(r))

    def _demorar(self, evento: str, intento: int, url: str, **contexto) -> None:
        espera = 5 * intento
        self._log.warning(evento, intento=intento, espera=espera, url=url,
                          **contexto)
        time.sleep(espera)

    # ── Catálogo, desde la vista normal ──────────────────────────────────────

    def _catalogo(self, n: str, pagina: int) -> Pagina | None:
        if self._cache and self._cache[0] == n and pagina == 1:
            return self._cache[1]
        resultado = self._pedir(CATALOGO.format(base=BASE, n=n, p=pagina))
        self._paginas_catalogo += 1
        if pagina == 1:
            self._cache = (n, resultado) if resultado is not None else None
        return resultado

    def foro(self, n: str) -> str | None:
        """El nombre del foro con su ruta, `Pasado / Ejercito Nacional`, o `None`
        si no existe.

        La ruta no es decorativa: hay tres foros «Ejercito Nacional» —Pasado,
        Presente y Futuro— que son temas distintos. Si el breadcrumb no termina
        en este foro queda el nombre pelado; dejar de bajarlo sería peor.
        """
        pagina = self._catalogo(n, 1)
        if pagina is None or pagina.soup.title is None:
            return None
        titulo = _texto(pagina.soup.title)
        if not titulo.startswith(PREFIJO_TITULO):
            return None

        migas = [(a.get("href", ""), _texto(a))
                 for a in pagina.soup.select("fieldset.breadcrumb a.crumb")
                 if "forumdisplay.php" in a.get("href", "")]
        if migas and migas[-1][0].endswith(f"?fid={n}"):
            nombre = " / ".join(texto for _, texto in migas)
        else:
            nombre = titulo.removeprefix(PREFIJO_TITULO)
        return nombre[:200] or None

    def paginas_del_catalogo(self, n: str) -> Iterator[list[HiloListado]]:
        """El catálogo de un foro, de a 20 hilos.

        Corta cuando una página no aporta ningún hilo nuevo: pasado el final, la
        vista normal devuelve la página 1 con 200.
        """
        vistos: set[str] = set()
        pagina = 1
        while True:
            resultado = self._catalogo(n, pagina)
            if resultado is None:
                return

            lote = [h for h in self._listados(resultado) if h.id not in vistos]
            if not lote:
                return
            vistos.update(h.id for h in lote)
            yield lote
            pagina += 1

    def _listados(self, pagina: Pagina) -> list[HiloListado]:
        salida = []
        for span in pagina.soup.select("span[id^=tid_]"):
            hilo = self._listado(span, pagina.ahora)
            if hilo is None:
                self._descartadas.add(span["id"])
            else:
                salida.append(hilo)
        return salida

    @staticmethod
    def _listado(span, ahora: datetime) -> HiloListado | None:
        """Una fila del catálogo, o `None` si le falta el conteo o la fecha.

        Así quedan afuera los hilos `Movido:`, que traen `-` en respuestas: son un
        enlace al hilo real, que figura en su propio foro.
        """
        fila = span.find_parent("tr")
        if fila is None:
            return None
        icono = fila.select_one("i.fa-comments")
        celdas = fila.find_all("td")
        fechas = celdas[-1].select("span.smalltext") if celdas else []
        if icono is None or not fechas:
            return None

        respuestas = _entero(str(icono.next_sibling or ""))
        ultimo = fecha(_texto(fechas[-1]), ahora)
        if respuestas is None or ultimo is None:
            return None

        return HiloListado(
            id=span["id"].split("_")[-1],
            titulo=_texto(span)[:200] or span["id"],
            respuestas=respuestas,
            ultimo=ultimo,
        )

    # ── Mensajes, desde el archive ───────────────────────────────────────────

    def pagina_de_hilo(self, t: str, pagina: int) -> Pagina | None:
        """Una página del archive, o `None` si el hilo no existe: eso llega como
        404 o como 200 con «El tema especificado no existe».

        Lanza si vino otra página que la pedida. Pasado el final el archive
        devuelve la 1 con 200, y caminarla reinsertaría sus mensajes; pasa cuando
        el hilo se achica mientras se lo recorre.
        """
        sufijo = "" if pagina == 1 else f"-{pagina}"
        resultado = self._pedir(f"{ARCHIVE}?thread-{t}{sufijo}.html")
        if resultado is None:
            return None

        error = resultado.soup.select_one("#content > div.error")
        if error is not None:
            if "no existe" in error.get_text():
                return None
            raise ErrorDeFuente(f"el archive contestó {_texto(error)!r} en el hilo {t}")

        actual, _ = self._numeracion(resultado)
        if actual != pagina:
            raise ErrorDeFuente(
                f"se pidió la página {pagina} del hilo {t} y vino la {actual}")
        return resultado

    def ultima_pagina(self, pagina: Pagina) -> int:
        return self._numeracion(pagina)[1]

    @staticmethod
    def _numeracion(pagina: Pagina) -> tuple[int, int]:
        """`(actual, última)` según `div.multipage`, que lista todas las páginas
        sin truncar. Sin ese bloque el hilo tiene una sola."""
        bloque = pagina.soup.select_one("div.multipage")
        if bloque is None:
            return 1, 1

        def numeros(tag: str) -> list[int]:
            return [int(x.get_text(strip=True)) for x in bloque.find_all(tag)
                    if x.get_text(strip=True).isdigit()]

        actuales = numeros("strong")
        actual = actuales[0] if actuales else 1
        return actual, max(numeros("a") + [actual])

    @staticmethod
    def fechas(pagina: Pagina) -> list[Fecha]:
        """Las fechas legibles de la página, para ubicar la ventana."""
        salida = []
        for nodo in pagina.soup.select("div.post div.dateline"):
            f = fecha(nodo.get_text(" ", strip=True), pagina.ahora)
            if f is not None:
                salida.append(f)
        return salida

    @staticmethod
    def posts(pagina: Pagina) -> tuple[list[tuple[str, Fecha]], int, int]:
        """`(posts, fechas ilegibles, vacíos)`.

        Las citas se podan: el archive las trae dentro de `div.message`, con su
        atribución, y dejarlas contaría dos veces lo citado. Un post que era sólo
        una cita queda vacío.

        Los ilegibles se cuentan en vez de descartarse: quien llama marca el hilo
        incompleto.
        """
        salida, fallos, vacios = [], 0, 0
        for post in pagina.soup.select("div.post"):
            cuerpo = post.select_one("div.message")
            if cuerpo is None:
                continue
            cuando = post.select_one("div.dateline")
            momento = (fecha(cuando.get_text(" ", strip=True), pagina.ahora)
                       if cuando else None)
            if momento is None:
                fallos += 1
                continue
            for cita in cuerpo.find_all("blockquote"):
                cita.decompose()
            texto = recomponer(cuerpo.get_text("\n").strip())
            if not texto:
                vacios += 1
                continue
            salida.append((texto, momento))
        return salida, fallos, vacios
