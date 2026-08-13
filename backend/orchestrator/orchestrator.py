"""
Orquestador — esqueleto.

Todavía no orquesta nada: solo se conecta a la base y se queda vivo. Está para
que el contenedor exista y quede verificado que puede importar `lib` y llegar
a MariaDB.

Cuando se implemente, acá va el ciclo que lee la tabla `schedule` y dispara las
tareas que correspondan.
"""

import json
import os
import sys
import time
from datetime import datetime

import requests

from lib.db_manager.database import check_connection

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

INTERVALO_SEGUNDOS = 300
API_BASE_URL = os.getenv("API_BASE_URL", "http://api:8404")


def get_schedules():
    """Consulta la API pública para obtener los schedules registrados."""
    response = requests.get(f"{API_BASE_URL}/schedules", timeout=10)
    response.raise_for_status()
    return response.json()

def scraper_youtube():
    pass

def main() -> None:
    check_connection()
    print(f"[{datetime.now():%Y-%m-%d %H:%M:%S}] orquestador arriba (sin tareas)", flush=True)
    while True:
        schedules = get_schedules()
        # print(f"[{datetime.now():%Y-%m-%d %H:%M:%S}] schedules: {json.dumps(schedules, ensure_ascii=False)}", flush=True)
        for schedule in schedules:
            print(f"[{datetime.now():%Y-%m-%d %H:%M:%S}] schedule: {json.dumps(schedule, ensure_ascii=False)}", flush=True)

            schedule.script_name
        time.sleep(INTERVALO_SEGUNDOS)


if __name__ == "__main__":
    main()
