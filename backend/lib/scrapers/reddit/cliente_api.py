"""
Cliente HTTP de Arctic Shift: el año en curso sale de acá.

Arctic Shift (`github.com/ArthurHeitmann/arctic_shift`) es un archivo de datos
públicos de Reddit mantenido por terceros. Es un proyecto personal sostenido con
donaciones y su README califica la API de «limited», así que acá se pide sólo lo
que un dump no puede tener —el año que todavía corre— y sin apurar. No usa
credenciales.
"""

import json
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from typing import Iterable

from .. import base
from .cliente import Comentario, Post, Ventana, comentario_de, post_de

BASE = "https://arctic-shift.photon-reddit.com/api"

# Tope de la fuente: pedir más devuelve 400.
POR_PAGINA = 100

# Deliberadamente por encima de lo necesario: con 0,35 s nunca se tocó el
# límite, y apurar gana minutos sobre una franja de dos horas que sobra.
PAUSA_SEGUNDOS = 0.5

TIMEOUT_SEGUNDOS = 45

# El 422 está acá porque aparece intermitente en peticiones idénticas a otras
# que funcionan.
TRANSITORIOS = (422, 500, 502, 503, 504)
REINTENTOS = 3

UA = "uy-social-topic-modeling/1.0 (investigacion academica)"


class ErrorDeFuente(Exception):
    """La fuente no contestó lo que se le pidió. Lo traduce el que llama."""


def _epoch(momento: datetime) -> int:
    """Los bordes de la ventana a epoch, **leyéndolos como UTC**.

    `timestamp()` sobre un naive usa la zona local, y el contenedor corre en
    `America/Montevideo`. Sin el `replace` la ventana se pedía corrida tres
    horas, en silencio.
    """
    return int(momento.replace(tzinfo=timezone.utc).timestamp())


class ClienteApi:
    """Paginación por cursor sobre `created_utc`, de a 100."""

    def __init__(self, log, pausa: float = PAUSA_SEGUNDOS):
        self._log = log
        self._pausa = pausa
        self._pedidos = 0

    def metricas(self) -> dict:
        return {"requests": self._pedidos}

    # ── Transporte ───────────────────────────────────────────────────────────

    def _pedir(self, ruta: str, **params) -> list[dict]:
        """El 429 no se reintenta: quedarse sin cupo no es una falla sino el
        límite de un servicio gratuito. Sale por `CuotaAgotada`, el job cierra en
        INTERRUPTED y el reset de las 00:30 lo devuelve a READY."""
        url = f"{BASE}{ruta}?" + urllib.parse.urlencode(params)
        for intento in range(REINTENTOS):
            self._pedidos += 1
            try:
                pedido = urllib.request.Request(url, headers={"User-Agent": UA})
                with urllib.request.urlopen(pedido, timeout=TIMEOUT_SEGUNDOS) as r:
                    time.sleep(self._pausa)
                    return json.loads(r.read()).get("data") or []
            except urllib.error.HTTPError as e:
                if e.code == 429:
                    raise base.CuotaAgotada(
                        "Arctic Shift cortó por límite de uso") from None
                if e.code not in TRANSITORIOS or intento == REINTENTOS - 1:
                    raise ErrorDeFuente(f"HTTP {e.code} en {ruta}") from None
            except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as e:
                if intento == REINTENTOS - 1:
                    raise ErrorDeFuente(f"{type(e).__name__} en {ruta}") from None
            time.sleep(self._pausa * (intento + 2))
        return []

    def _paginar(self, ruta: str, sub: str, ventana: Ventana) -> Iterable[dict]:
        """El cursor avanza al segundo siguiente del último registro, así que dos
        mensajes en el mismo segundo pueden partirse entre páginas. Ese borde no
        se puede cerrar acá: lo cubre la deduplicación por id del adaptador."""
        inicio, fin = ventana
        desde, hasta = _epoch(inicio), _epoch(fin)
        while True:
            lote = self._pedir(ruta, subreddit=sub, after=desde, before=hasta,
                               limit=POR_PAGINA, sort="asc")
            if not lote:
                return
            yield from lote
            if len(lote) < POR_PAGINA:
                return
            desde = int(lote[-1]["created_utc"]) + 1

    # ── La interfaz ──────────────────────────────────────────────────────────

    def subreddit(self, nombre: str) -> str | None:
        try:
            filas = self._pedir("/subreddits/search", subreddit=nombre, limit=1)
        except ErrorDeFuente as e:
            self._log.warning("subreddit_sin_resolver", subreddit=nombre, error=str(e))
            return None
        if not filas:
            return None
        return f"r/{filas[0].get('display_name') or nombre}"

    def posts(self, sub: str, ventana: Ventana) -> Iterable[Post]:
        for d in self._paginar("/posts/search", sub, ventana):
            p = post_de(d)
            if p is not None:
                yield p

    def comentarios(self, sub: str, ventana: Ventana) -> Iterable[Comentario]:
        for d in self._paginar("/comments/search", sub, ventana):
            c = comentario_de(d)
            if c is not None:
                yield c

    def posts_por_id(self, ids: list[str]) -> Iterable[Post]:
        for i in range(0, len(ids), POR_PAGINA):
            lote = ids[i:i + POR_PAGINA]
            for d in self._pedir("/posts/ids", ids=",".join(lote)):
                p = post_de(d)
                if p is not None:
                    yield p
