"""
El contrato con la fuente y el parseo que no depende de cómo se la consulte.

`adaptador.py` no sabe si detrás hay una sesión de X, un navegador o una prueba.
"""

import re
from datetime import datetime
from typing import Iterable, NamedTuple, Protocol

Ventana = tuple[datetime, datetime]


class ErrorDeFuente(Exception):
    """La fuente no contestó lo que se le pidió. Lo traduce el que llama."""


class Publicacion(NamedTuple):
    """Un tweet de la cuenta, que en el esquema es un `thread`.

    `respuestas` es lo que la fuente declara **sin abrirlo**, y hace de
    catálogo: si no se movió, el hilo se saltea.
    """
    id: str
    texto: str
    fecha: datetime
    respuestas: int


class Respuesta(NamedTuple):
    """El `id` es para no contarla dos veces dentro de una corrida y **nunca se
    guarda**: en la base un mensaje es su texto y su fecha, y no hay dónde poner
    el autor."""
    id: str
    texto: str
    fecha: datetime


class Cliente(Protocol):
    """De dónde salen los datos. Lo único que cambia entre implementaciones."""

    def cuenta(self, handle: str) -> str | None:
        """El nombre visible de la cuenta."""

    def publicaciones(self, handle: str, ventana: Ventana) -> Iterable[Publicacion]:
        """Lo que publicó esa cuenta en la ventana, sin retweets.

        Puede saltear lo posterior a la ventana —una respuesta no es anterior a
        su tweet— pero nunca lo anterior: un tweet de 2019 sigue recibiendo
        respuestas hoy.
        """

    def respuestas(self, tweet_id: str) -> Iterable[Respuesta]:
        """Las respuestas al tweet, **de cualquiera**.

        El corpus es la conversación alrededor de cuentas uruguayas, no el habla
        de uruguayos: filtrar por nacionalidad exigiría guardar quién es quién,
        que es lo que el esquema evita.
        """

    def metricas(self) -> dict:
        """Opcional. Lo que esta fuente sume al resumen de la corrida."""


def limpiar(texto: str) -> str:
    """Saca las menciones con las que X abre toda respuesta: son ruteo y no
    contenido, y dejarlas haría que el modelo encuentre «tópicos» que son gente
    contestándole al mismo."""
    texto = recomponer(texto or "")
    texto = re.sub(r"^(?:@\w+[\s​]*)+", "", texto)
    return re.sub(r"[ \t ]+", " ", texto).strip()


def recomponer(texto: str) -> str:
    """Rearma pares sustitutos UTF-16 sueltos, como en GameOver y Militaria.

    Acá pesa más: los tweets son emoji puro, y uno mal formado corta a pymysql
    dentro de `guardar` y cierra el job en ERROR.
    """
    if not any("\ud800" <= c <= "\udfff" for c in texto):
        return texto
    try:
        return texto.encode("utf-16", "surrogatepass").decode("utf-16")
    except UnicodeDecodeError:
        return "".join(c for c in texto if not ("\ud800" <= c <= "\udfff"))
