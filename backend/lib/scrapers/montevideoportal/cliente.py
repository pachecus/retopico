"""
Cliente de Montevideo Portal: HTTP, JSON y limpieza del contenido.

`adaptador.py` no importa `requests` ni sabe de HTML.

| Endpoint | Da |
| --- | --- |
| `POST ancomgetpag.aspx` con `uc,pag,order` | 10 comentarios con texto y fecha |
| `HEAD auc.aspx?<uc>` | el 302 a la URL canónica: sección y título |
| `GET auc.aspx?<uc>` | el `datePublished` del JSON-LD, para bisecar el año |

Ninguno necesita sesión ni API key.
"""

import html
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from urllib.parse import unquote

import requests

BASE = "https://www.montevideo.com.uy"
COMENTARIOS = f"{BASE}/ancomgetpag.aspx"
ARTICULO = f"{BASE}/auc.aspx"

NAVEGADOR = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)

# La fuente da hasta 83 pedidos/s con 8 hilos; con 4 la corrida entra en la
# franja de sobra y no hay por qué apretarla más.
CONCURRENCIA = 4

TIMEOUT_SEGUNDOS = 30
REINTENTOS_DE_RED = 3
TRANSITORIOS = {429, 500, 502, 503, 504}

# `datePublished` vive cerca del byte 3.500 de los 82 KB del artículo.
TOPE_LECTURA = 24_000

# El portal fecha en hora uruguaya; `date_m` va en UTC.
_OFFSET_UY = timedelta(hours=3)

_FECHA_PUBLICADA = re.compile(rb'"datePublished":\s*"(\d{4}-\d{2}-\d{2})')
_SECCION = re.compile(r"https?://[^/]+/([^/?#]+)/")
_SLUG = re.compile(r"/([^/]+)-uc\d+/?$")
_ETIQUETA = re.compile(r"<[^>]+>")
_SALTO = re.compile(r"<br\s*/?>", re.I)


class ErrorDeFuente(Exception):
    """La fuente falló de una forma que no es «esto no existe»."""


def momento(crudo: str) -> datetime | None:
    """`DD/MM/YYYY HH:MM:SS` en hora uruguaya → UTC sin huso.

    Sin fracción de segundo: con milisegundos, cada corrida volvería a insertar
    los mismos mensajes.
    """
    try:
        return datetime.strptime(crudo.strip(), "%d/%m/%Y %H:%M:%S") + _OFFSET_UY
    except (AttributeError, TypeError, ValueError):
        return None


def limpiar(crudo: str) -> str:
    """El texto que escribió la persona, sin el marcado del portal.

    Las menciones vienen como un `<a>` al perfil; queda el nick, que es lo que
    se leía.
    """
    texto = _SALTO.sub("\n", crudo or "")
    texto = _ETIQUETA.sub("", texto)
    texto = html.unescape(texto)
    return re.sub(r"[ \t]+", " ", texto).strip()


def seccion_de_url(destino: str) -> str | None:
    """`.../Ciencia-y-Tecnologia/Jorge-Drexler-uc708470` → `Ciencia-y-Tecnologia`."""
    m = _SECCION.match((destino or "").split("?")[0])
    return m.group(1) if m else None


def titulo_de_slug(destino: str) -> str | None:
    """`.../Justicia-imputo-a-Ruzok-uc963673` → `Justicia imputo a Ruzok`.

    Sin tildes ni signos: es como viene en la URL.
    """
    m = _SLUG.search((destino or "").split("?")[0])
    if not m:
        return None
    return re.sub(r"\s+", " ", unquote(m.group(1)).replace("-", " ")).strip() or None


class ClienteMvdPortal:
    """Los tres endpoints, con reintentos, contadores y pedidos de a lotes."""

    def __init__(self):
        self._local = threading.local()
        self._candado = threading.Lock()
        self.pedidos = 0
        self.reintentos = 0
        self.bloqueados = 0      # 403 de Cloudflare
        self.paginas_extra = 0
        # Las dos bisecciones del año pisan los mismos ids en sus primeros pasos.
        self._fechas: dict[int, str | None] = {}

    # ── plomería ────────────────────────────────────────────────────────────

    def _sesion(self) -> requests.Session:
        """Una por hilo.

        Compartir una sola baja el ritmo de 40 pedidos/s a 11: el pool de
        conexiones de `urllib3` serializa, y parece un límite de la fuente.
        """
        s = getattr(self._local, "sesion", None)
        if s is None:
            s = requests.Session()
            s.headers.update({"User-Agent": NAVEGADOR,
                              "Accept-Language": "es-UY,es;q=0.9"})
            self._local.sesion = s
        return s

    def _contar(self, campo: str, cuanto: int = 1) -> None:
        with self._candado:
            setattr(self, campo, getattr(self, campo) + cuanto)

    def _pedir(self, metodo: str, url: str, **kw):
        """La respuesta, o `ErrorDeFuente` si no se pudo."""
        ultimo = None
        for intento in range(REINTENTOS_DE_RED):
            self._contar("pedidos")
            try:
                r = self._sesion().request(metodo, url,
                                           timeout=TIMEOUT_SEGUNDOS, **kw)
                if r.status_code not in TRANSITORIOS:
                    return r
                ultimo = f"HTTP {r.status_code}"
                r.close()
            except requests.RequestException as e:
                ultimo = f"{type(e).__name__}"
            if intento < REINTENTOS_DE_RED - 1:
                self._contar("reintentos")
                time.sleep(1.5 * (intento + 1))
        raise ErrorDeFuente(f"{url}: {ultimo}")

    @staticmethod
    def _en_lote(fn, items):
        """En orden de entrada, que es lo que hace repetible una corrida."""
        with ThreadPoolExecutor(CONCURRENCIA) as ex:
            return list(ex.map(fn, items))

    # ── comentarios ─────────────────────────────────────────────────────────

    def pagina(self, uc: int, numero: int = 1) -> dict | None:
        """Una página de comentarios, o `None`.

        `null` contesta tanto un id que no existe como uno sin comentarios: para
        el corpus son lo mismo.
        """
        r = self._pedir("POST", COMENTARIOS,
                        data={"uc": uc, "pag": numero, "order": "F"})
        if r.status_code != 200:
            raise ErrorDeFuente(f"comentarios de {uc}: HTTP {r.status_code}")
        try:
            datos = r.json()
        except ValueError as e:
            raise ErrorDeFuente(f"comentarios de {uc}: {e}") from None
        return datos if isinstance(datos, dict) else None

    def sondear(self, ucs: list[int]) -> list[dict | None]:
        """La página 1 de cada id, en lote. Es el catálogo que el portal no da."""
        def una(uc):
            try:
                return self.pagina(uc, 1)
            except ErrorDeFuente as e:
                return {"_error": str(e)}
        return self._en_lote(una, ucs)

    def resto(self, uc: int, hasta: int) -> list[dict | None]:
        """Las páginas 2..`hasta`. `None` en la que no se pudo traer."""
        if hasta < 2:
            return []
        def una(numero):
            try:
                return self.pagina(uc, numero)
            except ErrorDeFuente:
                return None
        paginas = self._en_lote(una, range(2, hasta + 1))
        self._contar("paginas_extra", len(paginas))
        return paginas

    # ── ficha del artículo ──────────────────────────────────────────────────

    def ficha(self, uc: int) -> tuple[str | None, str | None]:
        """`(sección, título)` del 302, sin bajar cuerpo.

        Un 403 devuelve `(None, None)` y no lanza: contarlo como error dejaría
        el foro sin cerrar limpio para siempre.
        """
        try:
            r = self._pedir("HEAD", f"{ARTICULO}?{uc}", allow_redirects=False)
        except ErrorDeFuente:
            return None, None
        if r.status_code == 403:
            self._contar("bloqueados")
            return None, None
        if r.status_code != 302:
            return None, None
        destino = r.headers.get("Location", "")
        return seccion_de_url(destino), titulo_de_slug(destino)

    def fichas(self, ucs: list[int]) -> dict[int, tuple[str | None, str | None]]:
        return dict(zip(ucs, self._en_lote(self.ficha, ucs)))

    # ── fecha de publicación (sólo para bisecar) ────────────────────────────

    def fecha(self, uc: int) -> str | None:
        """`YYYY-MM-DD` del JSON-LD, o `None` si ese id no es un artículo.

        Un cuarto de los ids existen sin JSON-LD —galerías, videos—, y ahí la
        bisección sigue de largo.
        """
        if uc in self._fechas:
            return self._fechas[uc]
        valor = self._fecha(uc)
        self._fechas[uc] = valor
        return valor

    def fechas(self, ucs) -> list[str | None]:
        return self._en_lote(self.fecha, list(ucs))

    def _fecha(self, uc: int) -> str | None:
        try:
            r = self._pedir("GET", f"{ARTICULO}?{uc}", stream=True)
        except ErrorDeFuente:
            return None
        try:
            if r.status_code == 403:
                self._contar("bloqueados")
                return None
            if r.status_code != 200:
                return None
            crudo = b""
            for pedazo in r.iter_content(8192):
                crudo += pedazo
                m = _FECHA_PUBLICADA.search(crudo)
                if m:
                    return m.group(1).decode()
                if len(crudo) > TOPE_LECTURA:
                    return None
            return None
        finally:
            r.close()
