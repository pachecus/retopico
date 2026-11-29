"""Recolectores por red social.

Librería, no contenedor de Docker: la importa `orchestrators/collection`. Va acá
para que el código de recolección sea testeable sin levantar el ciclo entero.

Cada recolector expone `ejecutar(session, id_sm, log, plazo)`:

- **`session`** ya viene con el schedule en RUNNING y commiteado. El recolector
  commitea sus propios lotes.
- **`id_sm`** sale del schedule, no de una constante.
- **`plazo`** es cuándo vence la franja, o None. Se chequea entre hilos.
- Volver sin excepción cierra el job en FINISHED. `RecolectorInterrumpido` lo
  cierra en INTERRUPTED, que vuelve solo a READY en el reset. Cualquier otra
  excepción lo cierra en ERROR, que es terminal.

Cada red implementa un `Adaptador` con tres métodos —`resolver`, `hilos`,
`mensajes`— y nada más. El resto lo pone `base.py`: la ventana del corpus, la
atomicidad de las marcas, la reconciliación y los estados. Lo que sea «cómo se
recorre» vive en cada red, aunque a primera vista se parezcan.

Las que no entran en ese molde le pasan su propio recorrido a `correr()` por el
parámetro `caminar`, y heredan igual el contrato de las tres salidas.

Portados: YouTube, GameOver Uruguay, Reddit, UruguayMilitaria, Montevideo
Portal y Forobolso.
"""

from . import lang_detect
from .base import (
    Adaptador,
    Corrida,
    CuotaAgotada,
    Foro,
    Hilo,
    PlazoVencido,
    RecolectorInterrumpido,
    abrir,
    correr,
    recorrer,
)
from .registro import RECOLECTORES, RecolectorNoRegistrado, obtener
from . import (
    forobolso, gameover, montevideoportal, reddit, uruguaymilitaria, youtube,
)

__all__ = [
    "Adaptador", "Corrida", "CuotaAgotada", "Foro", "Hilo", "PlazoVencido",
    "RECOLECTORES", "RecolectorNoRegistrado", "RecolectorInterrumpido",
    "abrir", "correr", "forobolso", "gameover", "lang_detect", "montevideoportal", "obtener", 
    "recorrer","reddit", "uruguaymilitaria", "youtube",
]
