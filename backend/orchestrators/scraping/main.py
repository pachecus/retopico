"""
Orquestador de scraping — esqueleto.

Corre por su cuenta, en su propio contenedor. Dispara **por reloj**: lee la tabla
`schedule`, se fija cuáles llegaron a su hora y los ejecuta. No expone puerto ni
recibe pedidos — el frontend cambia la configuración a través de la API, que la
escribe en la base, y este proceso la lee en su próximo ciclo.

Por ahora sólo se conecta y se mantiene vivo, igual que el orquestador único que
reemplaza. El ciclo que lee `schedule` y los logs JSONL llegan en el paso
siguiente.
"""

import sys
import time
from datetime import datetime

from lib.db_manager.database import check_connection

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

INTERVALO_SEGUNDOS = 300


def main() -> None:
    check_connection()
    print(f"[{datetime.now():%Y-%m-%d %H:%M:%S}] orquestador de scraping arriba (sin tareas)", flush=True)
    while True:
        # Ciclo donde se leerá `schedule`
        time.sleep(INTERVALO_SEGUNDOS)


if __name__ == "__main__":
    main()
