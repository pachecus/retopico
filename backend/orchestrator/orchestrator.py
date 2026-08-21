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
from zoneinfo import ZoneInfo

import requests

from lib.db_manager.database import check_connection

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

INTERVALO_SEGUNDOS = 300
API_BASE_URL = os.getenv("API_BASE_URL", "http://api:8404")

def change_schedule_status(schedule_id, status, last_error=None):
    """Cambia el estado de un schedule en la API."""
    payload = {"status_s": status}

    if status in ["FINISHED", "ERROR"]:
        now_mvd = datetime.now(ZoneInfo("America/Montevideo")).strftime("%Y-%m-%dT%H:%M:%S")
        payload["last_run_s"] = now_mvd

    if status == "ERROR" and last_error:
        payload["last_error_s"] = last_error

    response = requests.patch(
        f"{API_BASE_URL}/scheduler/jobs/{schedule_id}",
        json=payload,
        timeout=10,
    )
    response.raise_for_status()


def get_schedules():
    """Consulta la API pública para obtener los schedules registrados."""
    response = requests.get(f"{API_BASE_URL}/scheduler/jobs", timeout=10)
    response.raise_for_status()
    return response.json()


def placeholder_scraper():
    """Scraper de placeholder para redes sociales que no tienen scraper implementado."""
    print(f"[{datetime.now(ZoneInfo('America/Montevideo')):%Y-%m-%d %H:%M:%S}] Placeholder scraper ejecutado", flush=True)

def call_scraper(social_media, schedule_id):
    """Llama al scraper correspondiente según la red social."""
    print(f"[{datetime.now(ZoneInfo('America/Montevideo')):%Y-%m-%d %H:%M:%S}] Llamando al scraper para la red social: {social_media}", flush=True)

    # TODO: aca van los scrapers de cada red social
    social_media_map = {
        "Youtube": placeholder_scraper,
        "X": placeholder_scraper,
        "Reddit": placeholder_scraper,
        "Forobolso": placeholder_scraper,
        "GameOver Uruguay": placeholder_scraper,
        "UruguayMilitaria": placeholder_scraper
    }

    scraper_function = social_media_map.get(social_media)

    if scraper_function:
        change_schedule_status(schedule_id, "RUNNING")
        scraper_function()
        change_schedule_status(schedule_id, "FINISHED")
    else:
        raise ValueError(f"No se reconoce la red social: {social_media}")


def main() -> None:
    check_connection()
    print(f"[{datetime.now(ZoneInfo('America/Montevideo')):%Y-%m-%d %H:%M:%S}] orquestador arriba", flush=True)

    while True:
        schedules = get_schedules()

        for schedule in schedules:
            # Obtener fecha y hora por separado. Va adentro del loop porque puede demorar en ejecutar scraper
            current_date = datetime.now(ZoneInfo('America/Montevideo')).strftime("%Y-%m-%d")
            current_time = datetime.now(ZoneInfo('America/Montevideo')).strftime("%H:%M")

            is_enabled = schedule["enabled_s"]
            already_ran = schedule["last_run_s"] and schedule["last_run_s"] >= current_date
            window_open = schedule["window_start_time_s"] <= current_time

            print(f"[{datetime.now(ZoneInfo('America/Montevideo')):%Y-%m-%d %H:%M:%S}] Evaluando tarea: {schedule['service_s']} - Habilitada: {is_enabled}, Ya ejecutada hoy: {already_ran}, Ventana abierta: {window_open}", flush=True)
            print(f"[{datetime.now(ZoneInfo('America/Montevideo')):%Y-%m-%d %H:%M:%S}] Evaluando tarea: {schedule['service_s']} - ultima ejecución: {schedule['last_run_s']}, ventana de tiempo: {schedule['window_start_time_s']}, estado: {schedule['status_s']}", flush=True)

            if is_enabled and not already_ran and window_open:
                print(f"[{datetime.now(ZoneInfo('America/Montevideo')):%Y-%m-%d %H:%M:%S}] Ejecutando tarea: {schedule['service_s']}", flush=True)
                try:
                    call_scraper(schedule["red_social"], schedule["id_schedule"])
                except Exception as e:
                    change_schedule_status(schedule["id_schedule"], "ERROR", str(e))
                    print(f"[{datetime.now(ZoneInfo('America/Montevideo')):%Y-%m-%d %H:%M:%S}] Error al ejecutar tarea: {schedule['service_s']} - {str(e)}", flush=True)

        time.sleep(INTERVALO_SEGUNDOS)


if __name__ == "__main__":
    main()
