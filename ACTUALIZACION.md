# Guía de actualización — al mergear `chore/refactor` a `main`

Lo que hay que hacer **fuera del código** para que una instalación que corre `main` pase a correr esta rama. El refactor no cambia lo que hace el sistema, pero sí nombres de carpetas, servicios y rutas, y eso obliga a tocar cosas que no viajan con el `git pull`.

Se va completando fase por fase. Última actualización: 2026-11-29 (lift → concentración).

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
| 9 | Cambiar la descripción del método de cobertura en la base | Cada instalación | Sí |

No hay migraciones de base en lo hecho hasta ahora. Lo único que toca la base es el paso 9: el texto de una fila del catálogo.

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

Si la base de prueba (`mariadb_test`) ya existía, hay que cambiarle también la descripción del paso 9. `preparar_base.sh` no vuelve a cargar el catálogo si ya está, y `db/test_catalogos_y_corpus.py` falla si no coincide con el README:

```bash
docker exec mariadb_test mariadb -utests -ptests --default-character-set=utf8mb4 social_media_test -e "UPDATE evaluation_method SET desc_em = 'Cobertura de los mensajes por las palabras de su tópico, contra una asignación al azar (concentración).' WHERE name_em = 'assignment_coverage';"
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
| Métrica de `assignment_coverage` en pantalla y en las guías | lift, lift normalizado | concentración, concentración ajustada. Los campos del resultado y de la API siguen siendo `lift`, `lift_max` y `lift_normalized`, y la columna del CSV de Comparar sigue siendo `lift_crudo` |

A quien tenga comandos guardados: `docker compose up -d processing_orchestrator` sigue igual; todo lo que nombre `scraping_orchestrator` hay que cambiarlo. Los marcadores a `/Scraping` dejan de andar.

El detalle completo de cada nombre está en [INVENTARIO_NOMBRES.md](INVENTARIO_NOMBRES.md), y el de la concentración en [INVENTARIO_CONCENTRACION.md](INVENTARIO_CONCENTRACION.md).

### 9. Cambiar la descripción del método de cobertura en la base

La descripción de `assignment_coverage` está en una fila del catálogo `evaluation_method`, que se cargó a mano con el SQL de `backend/lib/evaluation/README.md`, así que el `git pull` no la cambia. Se puede hacer en cualquier momento después del paso 3:

```bash
echo "UPDATE evaluation_method SET desc_em = 'Cobertura de los mensajes por las palabras de su tópico, contra una asignación al azar (concentración).' WHERE name_em = 'assignment_coverage';" | docker compose exec -T db sh -lc 'mariadb -uroot -p"$MARIADB_ROOT_PASSWORD" --default-character-set=utf8mb4 social_media_db'
```

Para comprobarlo:

```bash
echo "SELECT desc_em FROM evaluation_method WHERE name_em = 'assignment_coverage';" | docker compose exec -T db sh -lc 'mariadb -uroot -p"$MARIADB_ROOT_PASSWORD" --default-character-set=utf8mb4 social_media_db'
```

Tiene que terminar en "(concentración)." con la tilde bien. Si no se hace, la única diferencia es que la página de Tópicos sigue mostrando "(lift)" en la descripción del método.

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

### Lift → concentración (2026-11-29)

Origen del paso 9 y de la última fila del paso 8. La métrica de `assignment_coverage` pasa a llamarse concentración, y la normalizada, concentración ajustada, sólo en lo que se ve: pantallas, guías, README y la descripción del método. Lo que se guarda no cambia, así que las evaluaciones ya calculadas, las fichas y la copia de ClusterUY siguen sirviendo sin tocarlas. El paso 3 recarga el frontend con los textos nuevos, y el paso 9 cambia la descripción en la base.
