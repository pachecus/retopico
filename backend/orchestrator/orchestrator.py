"""
Orquestador — esqueleto.

Todavía no orquesta nada: solo se conecta a la base y se queda vivo. Está para
que el contenedor exista y quede verificado que puede importar `lib` y llegar
a MariaDB.

Cuando se implemente, acá va el ciclo que lee la tabla `schedule` y dispara las
tareas que correspondan.
"""

import sys
import time
from datetime import datetime

from lib.db_manager.database import check_connection

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

INTERVALO_SEGUNDOS = 300


def main() -> None:
    check_connection()
    print(f"[{datetime.now():%Y-%m-%d %H:%M:%S}] orquestador arriba (sin tareas)", flush=True)
    while True:
        # Ciclo donde se leerá el schedule
        time.sleep(INTERVALO_SEGUNDOS)


if __name__ == "__main__":
    main()
