# Guía de actualización — al mergear `chore/refactor` a `main`

Lo que hay que hacer **fuera del código** para que una instalación que corre `main` pase a correr esta rama. El refactor no cambia lo que hace el sistema, pero sí nombres de carpetas, servicios y rutas, y eso obliga a tocar cosas que no viajan con el `git pull`.

Se va completando fase por fase. Última actualización: 2026-11-28 (fase 9).

## Resumen

| # | Paso | Dónde | Obligatorio |
|---|---|---|---|
| 1 | Esperar a que no haya nada corriendo | Cada instalación | Sí |
| 2 | Traer el código | Cada instalación | Sí |
| 3 | Reconstruir y reiniciar el stack | Cada instalación | Sí |
| 4 | Mover los logs de recolección en el volumen | Cada instalación | Sí, si querés conservar el historial |
| 5 | Actualizar la copia del cluster | ClusterUY | Sí, antes de la próxima tarea en el cluster |
| 6 | Reconstruir el entorno de tests | Quien corra los tests | Sí |
| 7 | Borrar las carpetas que quedan vacías | Cada instalación | No |
| 8 | Avisar de los nombres que cambiaron | Equipo | Sí |

No hay migraciones de base en lo hecho hasta ahora.

## Paso a paso

### 1. Esperar a que no haya nada corriendo

El reinicio corta lo que esté en curso. Una recolección cortada puede dejar marcas de avance adelantadas, así que conviene hacerlo lejos de los horarios de los jobs.

- En la página de recolección (hoy "Scraping"): ningún job en RUNNING.
- En Tareas: ninguna tarea en RUNNING.

### 2. Traer el código

```bash
git pull
```

Desde este momento y hasta terminar el paso 3 la instalación queda inconsistente: el frontend recarga solo y ya pide las rutas nuevas, pero la API sigue sirviendo las viejas, y el contenedor del recolector queda montando una carpeta que ya no tiene código. Hacer el paso 3 enseguida.

### 3. Reconstruir y reiniciar el stack

```bash
docker compose up -d --build --remove-orphans
```

- `--build`: la imagen del recolector cambió (copia `orchestrators/collection` y `lib/collectors`).
- `--remove-orphans`: saca el contenedor `scraping_orchestrator`, que ya no existe en el Compose. El servicio nuevo es `collection_orchestrator`.

Para comprobarlo:

```bash
docker compose ps
```

```bash
docker logs --tail 5 collection_orchestrator
```

Tiene que aparecer `orquestador de recolección arriba`.

### 4. Mover los logs de recolección en el volumen

Los logs de las corridas viven en el volumen `logs`, en una carpeta por área. El área pasó de `scraping` a `collection`. Sin este paso los logs no se pierden, pero el historial de corridas de cada job deja de verse en la página.

```bash
docker exec collection_orchestrator sh -c 'test -e /app/logs/collection || mv /app/logs/scraping /app/logs/collection'
```

Si `collection/` ya existe (porque corrió algún job después del reinicio), mover los archivos adentro en vez de la carpeta:

```bash
docker exec collection_orchestrator sh -c 'mv /app/logs/scraping/* /app/logs/collection/ && rmdir /app/logs/scraping'
```

### 5. Actualizar la copia del cluster

En ClusterUY, **sin tareas en cola ni corriendo** (`squeue -u $USER` vacío). Los dos ejecutores cambiaron de carpeta:

| Antes | Ahora |
|---|---|
| `backend/orchestrators/processing_standalone/` | `backend/orchestrators/cluster/cluster_preprocessing/` |
| `backend/orchestrators/modeling_standalone/` | `backend/orchestrators/cluster/cluster_modeling/` |
| `cluster/preprocesar.sbatch` | `cluster/preprocessing.sbatch` |
| `cluster/modelo.sbatch` | `cluster/modeling.sbatch` |

```bash
cd ~/proyect/uy-social-topic-modeling && git pull
```

`git pull` mueve el código, pero lo que `run.sh --setup` había dejado adentro de las carpetas viejas (`.venv/`, `.cache/`, `logs/`) no está en git y queda donde estaba. Lo más seguro es rearmar el entorno de cada ejecutor en su carpeta nueva, como dice su README:

```bash
bash backend/orchestrators/cluster/cluster_preprocessing/run.sh --setup
```

```bash
bash backend/orchestrators/cluster/cluster_modeling/run.sh --setup
```

Después se pueden borrar las carpetas viejas (`processing_standalone/` y `modeling_standalone/`), guardando antes sus `logs/` si interesan.

**Sin probar**: los `run.sh` y los `.sbatch` nuevos pasaron el chequeo de sintaxis y los tests corren sus `main.py`, pero ninguno se ejecutó en ClusterUY después del cambio. La primera tarea que se lance es la prueba; conviene que sea una chica.

Lo que **no** cambia en el cluster: el comando `lanzar.sh <ID>`, los archivos que se suben y se bajan, el formato del YAML y del zip, y los nombres de los jobs de SLURM (`preproc-<ID>`, `modelo-<ID>`).

### 6. Reconstruir el entorno de tests

```bash
docker compose -f docker-compose.test.yml build
```

```bash
docker compose -f docker-compose.test.yml up -d --force-recreate api_test
```

### 7. Borrar las carpetas que quedan vacías

Después del `git pull` quedan en disco carpetas con el nombre viejo que git no puede sacar, porque tienen adentro cosas que no versiona:

- `backend/orchestrators/scraping/`: las carpetas vacías `lib/` y `logs/`, que eran puntos de montaje del contenedor viejo.
- `backend/lib/scrapers/`: `__pycache__` y, si existe, trabajo sin commitear (por ejemplo una carpeta de un recolector en desarrollo). **Revisar antes de borrar** y mover a `backend/lib/collectors/` lo que se quiera conservar.

### 8. Avisar de los nombres que cambiaron

| Qué | Antes | Ahora |
|---|---|---|
| Rutas de la API | `/scraping/config`, `/scraping/config/anio`, `/scraping/cobertura`, `/scraping/foros`, `/scraping/foros/{id_f}` | `/collection/...` (las viejas dan 404, sin alias) |
| Página del frontend | "Scraping", en `/Scraping` | "Recolección", en `/Recoleccion` |
| Servicio de Compose | `scraping_orchestrator` | `collection_orchestrator` |
| Carpetas | `orchestrators/scraping`, `lib/scrapers` | `orchestrators/collection`, `lib/collectors` |
| Scope de commits | `scrapers` | `collection` |
| Log por defecto del preprocesamiento en el cluster | `standalone_<fecha>.jsonl` | `cluster_<fecha>.jsonl` (solo cuando el pipeline no trae nombre) |

A quien tenga comandos guardados: `docker compose up -d processing_orchestrator` sigue igual; todo lo que nombre `scraping_orchestrator` hay que cambiarlo. Los marcadores a `/Scraping` dejan de andar.

El detalle completo de cada nombre está en [INVENTARIO_NOMBRES.md](INVENTARIO_NOMBRES.md).

## Registro por fase

### Fase 1 — Nombres y ubicación (2026-11-16)

Origen de los pasos 2 a 8. Ya aplicado en la máquina de desarrollo el 2026-11-16: pasos 1 a 4 y 6. Falta el paso 5 (ClusterUY) y el 7 (carpetas viejas, sin borrar).

### Fase 2 — Partir `crud.py` por dominio (2026-11-16)

No agrega pasos. `lib/db_manager/crud.py` pasó a ser la carpeta `lib/db_manager/crud/`, con los mismos nombres. Alcanza con el reinicio del paso 3: los procesos que ya están corriendo tienen el código viejo en memoria y siguen andando, pero no toman el nuevo hasta reiniciar.

Después del `git pull` puede quedar `backend/lib/db_manager/__pycache__/crud.*.pyc` del archivo viejo. No molesta (Python usa la carpeta), y se puede borrar.

### Fase 3 — Partir `api/main.py` en routers (2026-11-16)

No agrega pasos. La API se sigue arrancando con `uvicorn main:app` y sirve las mismas rutas. Como la API no recarga sola, **sin el reinicio del paso 3 sigue corriendo el código viejo** que tiene en memoria; el reinicio es lo que la pasa al nuevo.

### Fase 4 — Estados y reglas compartidas (2026-11-17)

No agrega pasos, pero hace **obligatorio el paso 5 antes de lanzar un modelo en el cluster**: `lib/nlp_processor` importa ahora `lib/dominio`, una carpeta nueva. Con `git pull` llega sola. Si la copia del cluster se actualiza copiando carpetas a mano, hay que llevar también `backend/lib/dominio/`; sin ella, `cluster_modeling` falla al arrancar con `ModuleNotFoundError: No module named 'lib.dominio'`. No hay que reinstalar nada: el paquete solo usa la librería estándar.

En el stack local alcanza con el reinicio del paso 3, que es lo que carga el código nuevo en la API y en los dos orquestadores.

### Fase 5 — Un solo alcance de run (2026-11-17)

No agrega pasos. Alcanza con el reinicio del paso 3, que carga el código nuevo en la API y en el orquestador de procesamiento. En el cluster no hay nada que hacer: sus ejecutores no usan estas consultas, trabajan con el CSV.

### Fase 6 — Errores y transacciones de la API (2026-11-17)

No agrega pasos. Alcanza con el reinicio del paso 3, que carga el código nuevo en la API. Las respuestas de error son las mismas.

### Fase 7 — Eficiencia en el backend (2026-11-25)

No agrega pasos. Alcanza con el reinicio del paso 3, que carga el código nuevo en la API y en el orquestador de procesamiento.

Para tener en cuenta: el análisis de evolución guarda en memoria lo leído de cada run, hasta 60. Con la caché llena, la API ocupa unos 300 MB más que antes. Se vacía al reiniciar la API.

### Fase 8 — Frontend: cliente único y estados (2026-11-27)

No agrega pasos. El paso 3 reconstruye la imagen del frontend y lo reinicia con el código nuevo; el paso 6 recrea el entorno de tests, que ahora le monta a los tests del backend `frontend/components/estados.py` (lo compara con `lib/dominio`).

Para tener en cuenta: ocho componentes del frontend cambiaron de nombre (por ejemplo `components/tasks.py` → `components/tareas.py`). Quien tenga cambios sin subir en esos archivos los va a ver como conflicto.

### Fase 9 — Un solo log nulo en los modelos (2026-11-28)

No agrega pasos. Alcanza con el reinicio del paso 3, que carga el código nuevo en el orquestador de procesamiento. Los modelos ya entrenados cargan igual.
