"""La fuente de ForoBolso (API de NodeBB) simulada, y un foro de prueba donde
guardar lo que traiga. La usan la corrida de recolección y el orquestador.

No es un `conftest.py` porque ya hay uno en `tests/`: con dos del mismo nombre, un
`from conftest import ...` podría tomar el equivocado. Quien use `foro_de_prueba`
lo importa: pytest encuentra las fixtures que están en el módulo del test.
"""

from datetime import datetime, timezone

import pytest

from conftest import nombre_unico
from lib.db_manager import crud
from lib.db_manager.models import Forum, Message, Thread
from lib.collectors.forobolso.cliente import ClienteForoBolso

ID_FOROBOLSO = 1


def ms(*fecha):
    return int(datetime(*fecha, tzinfo=timezone.utc).timestamp() * 1000)


def post(html, *fecha, **extra):
    """Un post como lo devuelve `/api/topic/{tid}`."""
    return {"content": html, "timestamp": ms(*fecha), **extra}


class FuenteFalsa:
    """Las respuestas de la API de NodeBB para una categoría y sus hilos."""

    def __init__(self, categoria, nombre, hilos):
        self.categoria = categoria
        self.nombre = nombre
        self.hilos = hilos  # {tid: [posts]}
        self.pedidos = []

    def responder(self, ruta):
        self.pedidos.append(ruta)
        if ruta.startswith(f"/api/category/{self.categoria}?"):
            topics = [{"tid": tid, "title": f"Hilo {tid}", "postcount": len(posts),
                       "timestamp": posts[0]["timestamp"], "lastposttime": posts[-1]["timestamp"]}
                      for tid, posts in self.hilos.items()]
            return {"name": self.nombre, "topics": topics, "pagination": {"pageCount": 1}}
        for tid, posts in self.hilos.items():
            if ruta.startswith(f"/api/topic/{tid}?"):
                return {"postcount": len(posts), "posts": posts}
        return None  # cualquier otra categoría: no existe

    def conectar(self, monkeypatch):
        """Que el cliente de ForoBolso le pida a esta fuente en vez de a la red."""
        monkeypatch.setattr(ClienteForoBolso, "_pedir", lambda cliente, ruta: self.responder(ruta))
        monkeypatch.setattr(ClienteForoBolso, "_esperar", lambda cliente: None)


@pytest.fixture
def foro_de_prueba(engine):
    """Una categoría nueva de ForoBolso, para no tocar las del corpus.

    Al terminar se borra con sus hilos y mensajes: si quedaran, los demás tests
    verían un corpus distinto del snapshot 2019.
    """
    from lib.db_manager.database import SessionLocal

    categoria = str(900000 + int(nombre_unico("")[1:7], 16) % 99999)
    with SessionLocal() as sesion:
        id_f = crud.crear_foro(sesion, ID_FOROBOLSO, categoria, "Sin nombre todavía").id_f
        sesion.commit()
    yield id_f, categoria
    with SessionLocal() as sesion:
        hilos = sesion.query(Thread.id_t).filter(Thread.id_f == id_f)
        sesion.query(Message).filter(Message.id_t.in_(hilos.scalar_subquery())).delete(synchronize_session=False)
        sesion.query(Thread).filter(Thread.id_f == id_f).delete(synchronize_session=False)
        sesion.query(Forum).filter(Forum.id_f == id_f).delete(synchronize_session=False)
        sesion.commit()


def mensajes_del_foro(session, id_f):
    """`(texto, fecha, idioma)` de lo guardado en el foro, en orden de inserción."""
    filas = (session.query(Message.message_m, Message.date_m, Message.language_m)
             .join(Thread, Thread.id_t == Message.id_t).filter(Thread.id_f == id_f)
             .order_by(Message.id_m).all())
    return [tuple(f) for f in filas]
