"""
Lectura de los dumps: un año cerrado sale de acá.

Dos JSONL por subreddit y por año, como los deja la herramienta de descarga de
Arctic Shift, en `dumps/<año>/r_<sub>_{comments,posts}.jsonl`. No se versionan
—cientos de MB, estáticos y reproducibles—; el README del módulo dice de dónde
salen.

**Un archivo vacío es un dump válido**: ese subreddit no tuvo nada ese año y el
foro cierra limpio. Que el archivo *no exista* es otra cosa —nadie lo bajó— y
ahí el foro se saltea sin tocar su marca.
"""

import json
from pathlib import Path
from typing import Iterable

from .cliente import Comentario, Post, Ventana, comentario_de, post_de

RAIZ = Path(__file__).resolve().parent / "dumps"


class ClienteDump:
    """Los dos archivos de un año. Nada de red, salvo el relleno de posts viejos."""

    def __init__(self, anio: int, log, api=None, raiz: Path = RAIZ):
        self._dir = raiz / str(anio)
        self._log = log
        self._api = api          # sólo para `posts_por_id`
        self._lineas = 0

    def metricas(self) -> dict:
        return {"lineas_leidas": self._lineas}

    def _archivo(self, sub: str, que: str) -> Path:
        return self._dir / f"r_{sub}_{que}.jsonl"

    def subreddit(self, nombre: str) -> str | None:
        """A un archivo no se le puede preguntar el nombre canónico, así que
        devuelve el que ya se usaba."""
        faltan = [p.name for p in (self._archivo(nombre, "comments"),
                                   self._archivo(nombre, "posts")) if not p.exists()]
        if faltan:
            self._log.warning("dump_faltante", subreddit=nombre,
                              directorio=str(self._dir), archivos=faltan)
            return None
        return f"r/{nombre}"

    def _registros(self, sub: str, que: str) -> Iterable[dict]:
        with self._archivo(sub, que).open(encoding="utf-8") as f:
            for n, linea in enumerate(f, 1):
                linea = linea.strip()
                if not linea:
                    continue
                self._lineas += 1
                try:
                    yield json.loads(linea)
                except json.JSONDecodeError:
                    # Una línea rota no justifica perder el año, pero si son
                    # muchas el archivo está mal.
                    self._log.warning("linea_ilegible", subreddit=sub,
                                      archivo=que, linea=n)

    def posts(self, sub: str, ventana: Ventana) -> Iterable[Post]:
        """El dump se pide con un día de margen a cada lado, así que ese margen
        se recorta acá. El filtro que define el corpus sigue siendo el de
        `insertar_mensajes`."""
        inicio, fin = ventana
        for d in self._registros(sub, "posts"):
            p = post_de(d)
            if p is not None and inicio <= p.fecha < fin:
                yield p

    def comentarios(self, sub: str, ventana: Ventana) -> Iterable[Comentario]:
        inicio, fin = ventana
        for d in self._registros(sub, "comments"):
            c = comentario_de(d)
            if c is not None and inicio <= c.fecha < fin:
                yield c

    def posts_por_id(self, ids: list[str]) -> Iterable[Post]:
        """Sale por la API porque el dump del año no los tiene: son seis
        requests para 2019 entero. Si falla, esos hilos quedan con su id por
        nombre y conservan sus mensajes."""
        if self._api is None or not ids:
            return []
        try:
            return self._api.posts_por_id(ids)
        except Exception as e:
            self._log.warning("relleno_de_posts_fallo", cantidad=len(ids),
                              error=f"{type(e).__name__}: {e}")
            return []
