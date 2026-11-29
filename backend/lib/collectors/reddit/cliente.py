"""
El contrato con la fuente y el parseo que las dos implementaciones comparten.

Dump y API **devuelven el mismo registro** —el dump es la respuesta de la fuente
volcada a un archivo—, así que el parseo vive acá una sola vez y cada
implementación aporta nada más que cómo iterar. El adaptador le pide a un
`Cliente` y no sabe de dónde salió: cambiar de fuente es escribir otra
implementación y ningún otro archivo.
"""

from datetime import datetime, timezone
from typing import Iterable, NamedTuple, Protocol

# Lo que Reddit deja en el cuerpo cuando el mensaje ya no está: lo borró su autor
# o lo sacó un moderador. La fila sobrevive, el texto no.
BORRADOS = frozenset(("[deleted]", "[removed]"))

Ventana = tuple[datetime, datetime]


class Post(NamedTuple):
    """Un post, que en el esquema es un `thread`. El `selftext` cuenta como el
    primer mensaje del hilo, igual que el post inicial de un tema en GameOver."""
    id: str
    titulo: str
    selftext: str
    fecha: datetime


class Comentario(NamedTuple):
    """El `id` sirve para no contarlo dos veces dentro de una corrida y **nunca
    se guarda**: en la base un mensaje es su texto y su fecha."""
    id: str
    post_id: str
    texto: str
    fecha: datetime


class Cliente(Protocol):
    """De dónde salen los datos. Lo único que cambia entre dump y API."""

    def subreddit(self, nombre: str) -> str | None:
        """El nombre canónico, o None si no se pudo resolver."""

    def posts(self, sub: str, ventana: Ventana) -> Iterable[Post]:
        ...

    def comentarios(self, sub: str, ventana: Ventana) -> Iterable[Comentario]:
        """**Sin orden garantizado.** Llegan por fecha, así que los de un mismo
        hilo vienen desparramados y el adaptador los agrupa."""

    def posts_por_id(self, ids: list[str]) -> Iterable[Post]:
        """Los hilos abiertos antes de la ventana que `posts()` no trae."""

    def metricas(self) -> dict:
        """Opcional. Lo que esta fuente sume al resumen de la corrida."""


def _utc(epoch) -> datetime:
    """A UTC y sin huso, que es la convención de `date_m` para las seis redes."""
    return datetime.fromtimestamp(int(epoch), timezone.utc).replace(tzinfo=None)


def post_de(d: dict) -> Post | None:
    """El cuerpo borrado se vacía en vez de descartar el post: el hilo y sus
    comentarios siguen existiendo."""
    if not d.get("id") or d.get("created_utc") is None:
        return None
    cuerpo = (d.get("selftext") or "").strip()
    return Post(
        id=d["id"],
        titulo=(d.get("title") or "").strip(),
        selftext="" if cuerpo in BORRADOS else cuerpo,
        fecha=_utc(d["created_utc"]),
    )


def comentario_de(d: dict) -> Comentario | None:
    """Descarta borrados y vacíos. Es el único filtro de contenido del recolector;
    el de la ventana es otra cosa y vive en `crud`."""
    texto = (d.get("body") or "").strip()
    if not texto or texto in BORRADOS:
        return None
    if not d.get("id") or d.get("created_utc") is None:
        return None
    enlace = d.get("link_id") or ""
    return Comentario(
        id=d["id"],
        # `t3_` es el prefijo de post en la nomenclatura de Reddit.
        post_id=enlace[3:] if enlace.startswith("t3_") else enlace,
        texto=texto,
        fecha=_utc(d["created_utc"]),
    )
