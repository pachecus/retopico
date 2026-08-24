"""
Orquestador de procesamiento — esqueleto.

Corre por su cuenta, en su propio contenedor. Dispara **por demanda**: consume la
tabla `run` como cola de trabajo, levantando la primera fila en `READY`. No
expone puerto ni recibe pedidos — la API inserta el run desde el frontend y este
proceso lo levanta en su próximo ciclo.

Se encarga del preprocesamiento, los modelos de tópicos y la evaluación. Va en un
contenedor aparte del de scraping porque una corrida puede durar horas y sus
dependencias son mucho más pesadas.

Por ahora sólo se conecta y se mantiene vivo. El ciclo que consume `run` y los
logs JSONL llegan en el paso siguiente.
"""

import sys
import time
from datetime import datetime

from lib.db_manager.database import check_connection

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

INTERVALO_SEGUNDOS = 60


def main() -> None:
    check_connection()
    print(f"[{datetime.now():%Y-%m-%d %H:%M:%S}] orquestador de procesamiento arriba (sin tareas)", flush=True)
    while True:
        # Ciclo donde se consumirá la cola de `run`
        time.sleep(INTERVALO_SEGUNDOS)


if __name__ == "__main__":
    main()
