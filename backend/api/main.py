"""
API REST pública. Es lo único que el frontend consume.

Usa `db_manager` como librería (importada en este mismo proceso), no como
servicio: no hay HTTP entre la API y la base.

Por ahora solo lo mínimo para que la cadena funcione de punta a punta. Los
endpoints con estadísticas se suman cuando el frontend los necesite.
"""

from contextlib import asynccontextmanager

from fastapi import FastAPI

from lib.db_manager.database import check_connection

from evolucion import router as evolucion_router
from routers import (
    general, modelos, instancias, prompts, mensajes, scheduler, preprocesamiento, collection,
    snapshots, runs, evaluaciones, runs_importados, topicos, cluster,
)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Falla rápido si la base no está accesible, en vez de arrancar y contestar
    500 en cada request."""
    check_connection()
    yield


app = FastAPI(title="uy-social-topic-modeling API", version="0.1.0", lifespan=lifespan)
app.include_router(evolucion_router)  # evolución de tópicos en el tiempo
# Un router por recurso, en el orden en que sus endpoints aparecían en este archivo.
app.include_router(general.router)
app.include_router(modelos.router)
app.include_router(instancias.router)
app.include_router(prompts.router)
app.include_router(mensajes.router)
app.include_router(scheduler.router)
app.include_router(preprocesamiento.router)
app.include_router(collection.router)
app.include_router(snapshots.router)
app.include_router(runs.router)
app.include_router(evaluaciones.router)
app.include_router(runs_importados.router)
app.include_router(topicos.router)
app.include_router(cluster.router)
