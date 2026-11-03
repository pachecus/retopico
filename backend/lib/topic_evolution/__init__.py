"""
Tópicos en el tiempo
====================
Sigue cómo nacen, cambian, se fusionan y desaparecen los temas de una
semana a la otra, vinculando los tópicos de runs sobre ventanas consecutivas.

Hoy cada run produce su lista de tópicos y nada la conecta con la de otro run
(`DynamicTopic` guarda un tópico por run, no por tema). Esta librería arma esa
conexión sin importar el modelo que haya producido los tópicos: BTM, BERTopic o
el modelo LLM.

    from lib.topic_evolution import analizar, leer_serie
    ventanas = leer_serie(session, [21, 22, 31])
    analisis = analizar(ventanas, metodo="palabras", umbral=0.3)
    analisis.resumen()

Qué hay:

- `tipos`: `Ventana` y `TopicoVentana`, en memoria.
- `similitud`: qué tan parecidos son los tópicos de dos ventanas (por mensajes,
  por palabras, por centroides de embeddings).
- `ventanas`: las ventanas de una serie (largo y superposición en días) y su
  geometría sacada de las fechas.
- `vinculos`: `analizar`, que da los vínculos, los eventos (nace, muere, continúa,
  se divide, se fusiona) y las corrientes, `comparar_modos`, con las dos formas de
  armarlas, y `comparar_sin_superposicion`,
  que repite el análisis salteando ventanas hasta que no se pisen.
- `controles`: comprobaciones sobre datos de los que se conoce la respuesta.
- `lectura`: arma las ventanas desde la base, en solo lectura.

Sólo la lectura toca la base; el resto trabaja sobre tipos en memoria. No escribe
nada: las series las crea la API (`backend/api/evolucion.py`) y las muestra el
frontend (`frontend/pages/Evolucion.py`).

Ejecutar desde `backend/`: `python -m lib.topic_evolution --help`.
"""

from .controles import acuerdo_con_mensajes
from .similitud import METODOS, matriz_score, por_mensajes, por_palabras
from .tipos import TopicoVentana, Ventana
from .ventanas import generar_ventanas, geometria, salto_sin_superposicion
from .vinculos import (
    MODOS_DE_CORRIENTES,
    Analisis,
    Corriente,
    Evento,
    Vinculo,
    analizar,
    comparar_modos,
    comparar_sin_superposicion,
)

__all__ = [
    "Analisis", "Evento", "Corriente", "METODOS", "MODOS_DE_CORRIENTES", "TopicoVentana", "Ventana", "Vinculo",
    "acuerdo_con_mensajes", "analizar", "comparar_modos", "comparar_sin_superposicion", "generar_ventanas", "geometria",
    "matriz_score", "por_mensajes", "por_palabras", "salto_sin_superposicion",
]


def leer_serie(*args, **kwargs):
    """Ver `lectura.leer_serie`. Se importa acá adentro para que usar la librería
    con datos en memoria no exija SQLAlchemy."""
    from .lectura import leer_serie as _leer_serie

    return _leer_serie(*args, **kwargs)
