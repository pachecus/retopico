"""
El contrato con la fuente y el parseo que no depende de cómo se la consulte.

El foro es una cuenta, el hilo un tweet de esa cuenta y los mensajes las
respuestas a ese tweet. Es la misma forma que YouTube —canal, video,
comentarios— y que Reddit —subreddit, post, comentarios—, así que X deja de ser
la rara del conjunto.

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

    `respuestas` es lo que la fuente dice que tiene **sin abrirlo**, y es lo que
    hace de catálogo: si no se movió, el hilo se saltea. Resultó que X sí tiene
    catálogo, sólo que a nivel de tweet y no de cuenta.
    """
    id: str
    texto: str
    fecha: datetime
    respuestas: int


class Respuesta(NamedTuple):
    """Una respuesta al tweet. El `id` sirve para no contarla dos veces dentro
    de una corrida y **nunca se guarda**: en la base un mensaje es su texto y su
    fecha, y no hay dónde poner el autor."""
    id: str
    texto: str
    fecha: datetime


class Cliente(Protocol):
    """De dónde salen los datos. Lo único que cambia entre implementaciones."""

    def cuenta(self, handle: str) -> str | None:
        """El nombre canónico de la cuenta, o `None` si no se pudo resolver."""

    def publicaciones(self, handle: str, ventana: Ventana) -> Iterable[Publicacion]:
        """Lo que esa cuenta publicó dentro de la ventana, sin retweets.

        Puede saltear lo posterior a la ventana: una respuesta no puede ser
        anterior a su tweet. Lo anterior no, nunca — un tweet de 2019 puede
        seguir recibiendo respuestas hoy.
        """

    def respuestas(self, tweet_id: str) -> Iterable[Respuesta]:
        """Las respuestas a ese tweet.

        **Incluye las de cualquiera**, sea de donde sea. El corpus es la
        conversación alrededor de cuentas uruguayas, no el habla de uruguayos:
        filtrar por nacionalidad exigiría leer el perfil de cada uno y guardar
        quién es quién, que es justo lo que el esquema evita.
        """

    def metricas(self) -> dict:
        """Opcional. Lo que esta fuente sume al resumen de la corrida."""


def limpiar(texto: str) -> str:
    """El texto de un tweet, listo para guardar.

    Se sacan las menciones del arranque —`@cuenta @otra` con las que X abre toda
    respuesta— porque son ruteo, no contenido: dejarlas haría que el modelo
    encuentre "tópicos" que son sólo gente contestándole al mismo.
    """
    texto = recomponer(texto or "")
    texto = re.sub(r"^(?:@\w+[\s​]*)+", "", texto)
    return re.sub(r"[ \t ]+", " ", texto).strip()


def recomponer(texto: str) -> str:
    """Rearma pares sustitutos UTF-16 sueltos, como en GameOver y Militaria.

    Acá pesa más que en los foros: los tweets son emoji puro, y uno solo mal
    formado corta a pymysql dentro de `guardar` y cierra el job en ERROR.
    """
    if not any("\ud800" <= c <= "\udfff" for c in texto):
        return texto
    try:
        return texto.encode("utf-16", "surrogatepass").decode("utf-16")
    except UnicodeDecodeError:
        return "".join(c for c in texto if not ("\ud800" <= c <= "\udfff"))
