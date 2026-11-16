# Inventario de nombres — fase 1, paso 1.1

Rama: `chore/refactor` · Fecha: 2026-11-16 · Estado: **validado y aplicado** (ver el cierre de la fase 1 en el plan)

Es la tabla "nombre viejo → nombre nuevo" de la fase 1 de [PLAN_REFACTOR.md](PLAN_REFACTOR.md). Fuera de lo que figura acá no se renombra nada.

Relevado sobre el código de la rama: "scrap" aparece en 94 archivos y "standalone" en 35.

## Criterio

| Término de hoy | En inglés (carpetas, servicios, rutas, módulos) | En español (clases, funciones, textos, documentación) |
|---|---|---|
| scraping | `collection` | recolección |
| scraper | `collector` | recolector |
| scrapea, scrapear | — | recolecta, recolectar |
| un scrape | — | una recolección |
| standalone | `cluster_*` | ejecutor del cluster |

**Los tests se llaman como lo que prueban**, igual que hoy (`test_orquestador_processing.py`, `test_preprocessing.py`, `test_formularios_tareas.py`): el nombre de la carpeta, la librería o la página. Esto corrige la tabla del plan, que los ponía todos en español.

---

## Parte A — Recolección

### A1. Carpetas y archivos (`git mv`)

| Hoy | Nuevo | Archivos |
|---|---|---|
| `backend/orchestrators/scraping/` | `backend/orchestrators/collection/` | 5 |
| `backend/lib/scrapers/` | `backend/lib/collectors/` | 33 |
| `frontend/pages/Scraping.py` | `frontend/pages/Recoleccion.py` | 1 |
| `backend/tests/api/test_scheduler_y_scraping.py` | `test_scheduler_y_collection.py` | 1 |
| `backend/tests/db/test_orquestador_scraping.py` | `test_orquestador_collection.py` | 1 |
| `backend/tests/db/test_scrapers_corrida.py`, `test_scrapers_redes.py` | `test_collectors_corrida.py`, `test_collectors_redes.py` | 2 |
| `backend/tests/unit/test_scrapers_apis.py`, `_foros.py`, `_fuentes.py`, `_texto.py` | `test_collectors_apis.py`, `_foros.py`, `_fuentes.py`, `_texto.py` | 4 |
| `frontend/tests/test_formularios_scraping.py` | `test_formularios_recoleccion.py` | 1 |
| `backend/tests/referencias/forma_scraping_y_corpus.json` | `forma_recoleccion_y_corpus.json` | 1 |

Las subcarpetas de cada red (`youtube/`, `reddit/`, `forobolso/`, `gameover/`, `montevideoportal/`, `uruguaymilitaria/`) y sus archivos (`adaptador.py`, `cliente.py`) no cambian de nombre.

### A2. Contratos (lo que ve algo de afuera del código)

| Qué | Hoy | Nuevo | Dónde |
|---|---|---|---|
| Ruta | `GET /scraping/config` | `GET /collection/config` | `api/main.py:1432` |
| Ruta | `PUT /scraping/config/anio` | `PUT /collection/config/anio` | `api/main.py:1446` |
| Ruta | `GET /scraping/cobertura` | `GET /collection/cobertura` | `api/main.py:1483` |
| Ruta | `GET /scraping/foros` | `GET /collection/foros` | `api/main.py:1495` |
| Ruta | `POST /scraping/foros` | `POST /collection/foros` | `api/main.py:1501` |
| Ruta | `PATCH /scraping/foros/{id_f}` | `PATCH /collection/foros/{id_f}` | `api/main.py:1514` |
| Ruta | `DELETE /scraping/foros/{id_f}` | `DELETE /collection/foros/{id_f}` | `api/main.py:1528` |
| Servicio y contenedor de Compose | `scraping_orchestrator` | `collection_orchestrator` | `docker-compose.yml:85`, `:89` |
| Área de logs | `"scraping"` | `"collection"` | `api/main.py:1391`, `:1407`, `:1420`; `orchestrators/scraping/main.py:67` |
| URL de la página | `/Scraping` | `/Recoleccion` | Sale del nombre del archivo |
| Scope de commits | `scrapers` | `collection` | `commitlint.config.js` |

- Los identificadores de operación de OpenAPI salen del nombre de la función y la ruta, así que los 7 cambian solos.
- Las rutas `/scheduler/*` (11) no cambian.
- El frontend llama a estas rutas en `pages/Scraping.py` (9 lugares), `pages/Dashboard.py:54` y `components/sources.py:30`.

### A3. Identificadores de código

| Hoy | Nuevo | Dónde |
|---|---|---|
| `crud.config_de_scraping` | `crud.config_de_recoleccion` | `crud.py:2588` |
| `config_de_scraping` (función del endpoint) | `config_de_recoleccion` | `api/main.py:1433` |
| `lib.scrapers` (paquete, 10 imports) | `lib.collectors` | Orquestador, tests y los 6 subpaquetes |
| `ScraperInterrumpido` | `RecolectorInterrumpido` | `lib/scrapers/base.py:16` y 24 usos más |
| `ScraperNoRegistrado` | `RecolectorNoRegistrado` | `lib/scrapers/registro.py:7` y 3 usos |
| `SCRAPERS` | `RECOLECTORES` | `lib/scrapers/registro.py:13` y 4 usos |
| `scraping_now` | `collecting_now` | `frontend/pages/Dashboard.py:129` a `:131` |
| `lib-scrapers-requirements.txt` | `lib-collectors-requirements.txt` | `orchestrators/scraping/Dockerfile` (nombre de la copia en la imagen) |
| `scraping-requirements.txt`, `scrapers-requirements.txt` | `collection-requirements.txt`, `collectors-requirements.txt` | `backend/tests/Dockerfile` (ídem) |

`CuotaAgotada`, `PlazoVencido` y `obtener` no cambian.

En los tests: la fixture `scraper_falso` pasa a `recolector_falso`, el módulo cargado como `"orquestador_scraping"` a `"orquestador_collection"`, y 8 funciones de test que llevan "scraper" o "scraping" en el nombre cambian esa palabra por "recolector" o "recoleccion".

### A4. Textos que se ven

Interfaz:

| Dónde | Hoy | Nuevo |
|---|---|---|
| Menú (`components/sidebar.py:145`) | "Scraping" · "Qué se scrapea, cuándo y cómo salió." | "Recolección" · "Qué se recolecta, cuándo y cómo salió." |
| Título de la página (`Scraping.py:40`, `:214`) | "Scraping · ReTópico", "Scraping" | "Recolección · ReTópico", "Recolección" |
| `Scraping.py:216` | "…qué se scrapea, a qué hora…" | "…qué se recolecta, a qué hora…" |
| `Scraping.py:241` | "Un scrape …" | "Una recolección …" (cambia el género del resto de la frase) |
| `Scraping.py:265` | "señal de un scrape cortado." | "señal de una recolección cortada." |
| `Scraping.py:76`, `:84`, `:99`, `:788`, `:810`, `:835`, `:894` | "scraper", "scrapers" | "recolector", "recolectores" |
| `Dashboard.py:132` | "scraping corriendo" | "recolección corriendo" |
| `Dashboard.py:134` | "scraping detenido" | "recolección detenida" |
| `Dashboard.py:137` | "Scraping sin nada corriendo en este momento." | "Recolección sin nada corriendo en este momento." |
| `Dashboard.py:173` | "Scraping detenido: N schedule(s) en ERROR." | "Recolección detenida: N schedule(s) en ERROR." |
| `Dashboard.py:175`, `:180` | "Ir a Scraping" | "Ir a Recolección" |
| `Dashboard.py:179` | "…el scraper los saltea." | "…el recolector los saltea." |
| `Mensajes.py:312` | "…habilitadas para scrapear…" | "…habilitadas para recolectar…" |
| `Grilla.py:314`, `Snapshots.py:77`, `Tareas.py:475` | "el scraper" | "el recolector" |

Backend:

| Dónde | Hoy | Nuevo |
|---|---|---|
| Aviso al mover la ventana (`crud.py:2624`), que la API devuelve | "…el scraper relee y suma sólo lo que falta." | "…el recolector relee y suma sólo lo que falta." |
| Error de `registro.py:34`, que queda en el log | "No hay scraper para la red …" | "No hay recolector para la red …" |
| Arranque del orquestador (`main.py:155`) | "orquestador de scraping arriba" | "orquestador de recolección arriba" |
| Descripciones de OpenAPI (docstrings de `main.py:114`, `:1497`, `:1516`) | "el scraper" | "el recolector" |

Los tests que fijan estos textos (`test_dashboard.py`, `test_portada.py`) se actualizan en el mismo commit que el texto.

### A5. Comentarios y documentación

Se aplica el criterio de arriba, sin tabla línea por línea: 120 menciones en 19 archivos `.md` (el `README.md` raíz tiene 32, con el mapa de carpetas y los enlaces), más los comentarios y docstrings de código, `.env.example`, `docker-compose.yml` y `backend/.coveragerc`.

### A6. Lo que no se toca

| Qué | Por qué |
|---|---|
| Las 2 migraciones de Alembic que nombran "scraping" (`a4c4808c84f4`, `80687380337a`) | Son historia ya aplicada. Quedan como las únicas apariciones de la palabra |
| La clave `anio_inicio_scraping` | **Ya no existe**: la migración `80687380337a` la borró. El plan la daba como decisión pendiente; no hay nada que decidir |
| Los valores de `service_s` guardados en la tabla `schedule` | Es texto libre que se carga a mano, son datos |
| Las rutas `/scheduler/*` y la tabla `schedule` | Nombran el calendario, no la recolección |

### A7. Dos casos para que decidas

1. **El ejemplo del formulario** (`Scraping.py:580`): `placeholder="ej. scraper_mercadolibre"`, y los tests usan `scraper_reddit` y `scraper_nuevo` como valores de `service_s`. Si los servicios ya cargados en tu base se llaman `scraper_*`, cambiar el ejemplo a `recolector_*` lo deja distinto de los datos. Propongo cambiar el ejemplo y los valores de los tests, y dejar los datos como están.
2. **Un comentario que ya estaba viejo** (`lib/scrapers/youtube/cliente.py:4` y `:33`): nombra un archivo `scraper.py` que no existe; hoy es `adaptador.py`. Cambiar solo la palabra daría `recolector.py`, que tampoco existe. Propongo poner `adaptador.py`.

---

## Parte B — Ejecutores del cluster

### B1. Carpetas y archivos (`git mv`)

| Hoy | Nuevo | Archivos |
|---|---|---|
| `backend/orchestrators/processing_standalone/` | `backend/orchestrators/cluster/cluster_preprocessing/` | 7 |
| `backend/orchestrators/modeling_standalone/` | `backend/orchestrators/cluster/cluster_modeling/` | 6 |
| `backend/orchestrators/cluster/preprocesar.sbatch` | `backend/orchestrators/cluster/preprocessing.sbatch` | 1 |
| `backend/orchestrators/cluster/modelo.sbatch` | `backend/orchestrators/cluster/modeling.sbatch` | 1 |
| `backend/tests/unit/test_processing_standalone.py` | `test_cluster_preprocessing.py` | 1 |
| `backend/tests/unit/test_modeling_standalone.py` | `test_cluster_modeling.py` | 1 |

Los archivos de adentro (`main.py`, `config.py`, `csv_io.py`, `nombres.py`, `run.sh`, `requirements.txt`) no cambian de nombre. `lanzar.sh`, `correo.sh`, `entorno.sh` y `preparar_modelos.sh` quedan donde están.

### B2. Contratos e identificadores

| Qué | Hoy | Nuevo | Dónde |
|---|---|---|---|
| Área de logs | `"processing_standalone"` | `"cluster_preprocessing"` | `processing_standalone/main.py:136` |
| Área de logs | `"modeling_standalone"` | `"cluster_modeling"` | `modeling_standalone/main.py:116` |
| Función | `nombre_corrida_standalone` | `nombre_corrida_cluster` | `processing_standalone/nombres.py:10` y 3 usos |
| Fixtures de test | `processing_standalone`, `modeling_standalone` | `cluster_preprocessing`, `cluster_modeling` | `backend/tests/conftest.py:88`, `:94` y unos 50 usos en los dos tests |
| Texto de error de la API (400) | "(la salida de orchestrators/processing_standalone)" | "(la salida de orchestrators/cluster/cluster_preprocessing)" | `api/main.py:2156` |
| Texto de error de la API (400) | "resultado de modeling_standalone" | "resultado de cluster_modeling" | `api/main.py:2315` |

No cambian: los nombres de los jobs de SLURM (`preproc-<ID>`, `modelo-<ID>`), el nombre de los archivos que se suben y bajan del cluster, el formato del YAML y del zip, ni el comando `lanzar.sh <ID>` que arma el frontend (`components/cluster.py:22`).

### B3. Rutas que hay que corregir al mover

| Dónde | Qué |
|---|---|
| `run.sh` de los dos ejecutores | Calculan `backend/` subiendo dos niveles: pasan a tres. También la ruta a `../cluster/correo.sh` y `entorno.sh`, que pasa a `../` |
| `preprocesar.sbatch:32`, `modelo.sbatch:54` | Llaman a `run.sh` por ruta |
| `lanzar.sh:122`, `:127`, `:134` | Llaman a los dos `.sbatch` por nombre |
| `.gitignore:34`, `:35` | `.cache/` y `logs/` del ejecutor de preprocesamiento |
| `backend/.coveragerc:13`, `:14` | Carpetas que se miden |
| `backend/tests/conftest.py`, `e2e/test_cluster.py:64`, `:79` | Cargan los ejecutores por nombre de carpeta |
| `backend/api/requirements.txt:6` y 8 docstrings de `api/main.py` | Comentarios que nombran las carpetas |
| 12 archivos `.md` | Enlaces relativos entre README |

---

## Parte C — Un solo nombre para cada cosa

### C1. Lo que propongo cambiar

Todo ya está en las partes A y B; acá queda dicho qué disparidad resuelve cada cosa.

| Lo mismo, con nombres distintos | Queda |
|---|---|
| `orchestrators/scraping`, `lib/scrapers`, `/scraping/*`, página "Scraping", scope `scrapers` | `collection` / `collectors` / recolección |
| `processing_standalone` (solo preprocesa) frente a `lib/preprocessing` y `/preprocessing/*` | `cluster_preprocessing` |
| `preprocesar.sbatch` (verbo en español) y `modelo.sbatch` (sustantivo en español) frente a sus ejecutores en inglés | `preprocessing.sbatch`, `modeling.sbatch` |
| "processing" como orquestador local y como ejecutor del cluster | Solo el orquestador local: `orchestrators/processing/`, `processing_orchestrator`, área de logs `processing` |
| "standalone" y "ejecutor del cluster" en la documentación | "ejecutor del cluster" |

### C2. Disparidades que encontré y propongo dejar

| Disparidad | Por qué dejarla |
|---|---|
| `lib/nlp_processor` frente a `cluster_modeling` y la página "Modelos" | Renombrar el paquete puede romper la carga de los modelos ya entrenados. No lo probé; habría que probarlo antes de proponerlo |
| La interfaz dice "tarea"; el código, la base y la API dicen `run` | Es parejo en todo el sistema. Queda en un glosario |
| Página "Pipelines" frente a las rutas `/preprocessing/*` | La página edita pipelines; la ruta agrupa pipelines, módulos y sandbox. No nombran lo mismo |
| `/scheduler/*` y `/collection/*` en la misma página y el mismo test | Calendario y contenido: son dos cosas |

### C3. Componentes del frontend: decisión tuya

Las páginas están en español y sus componentes mezclan idiomas. Los que tienen par directo:

| Componente | Página que lo usa | Si se unifica | Lo importan |
|---|---|---|---|
| `components/tasks.py` | `Tareas.py` | `tareas.py` | 4 archivos |
| `components/comparison.py` | `Comparar.py` | `comparar.py` | 3 |
| `components/comparison_guide.py` | `Comparar.py` | `guia_comparar.py` | 1 |
| `components/sources.py` | Tareas, Mensajes (redes y foros) | `fuentes.py` | 5 |
| `components/language.py` | Mensajes, Tareas (filtro de idioma) | `idioma.py` | 5 |
| `components/metric_guide.py`, `topic_map.py`, `topic_quality.py` | `Topicos.py` | `guia_metricas.py`, `mapa_topicos.py`, `calidad_topicos.py` | — |

Ya están en español: `evolucion.py`, `tendencias.py`, `grilla.py`, `colores.py`. Quedarían en inglés por ser genéricos: `api.py`, `ui.py`, `sidebar.py`, `cluster.py`, `sankey.py`.

Mi recomendación es **no hacerlo en esta fase**: no pediste idioma sino nombres distintos para lo mismo, son 8 archivos con sus imports, y la fase 8 va a reorganizar justo esta carpeta. Si lo querés, entra ahí.

---

## Fuera del repo, al desplegar

| Qué | Acción |
|---|---|
| Contenedor `scraping_orchestrator` | Queda huérfano: `docker compose up -d --remove-orphans` |
| Volumen `logs` | Mover `scraping/` a `collection/`; si no, el historial de corridas deja de verse en la página |
| Volumen `logs`, áreas del cluster | Si hay logs en `processing_standalone/` o `modeling_standalone/`, moverlos igual |
| Copia del repo en ClusterUY | Actualizarla sin tareas en curso. Mover `.cache/`, `.venv/` y `logs/` de los ejecutores a las carpetas nuevas, o volver a correr `run.sh --setup` |
| Marcadores o enlaces a `/Scraping` | Pasan a `/Recoleccion` |

## Lo que necesito que valides

1. El criterio de la primera tabla (collection / recolección, collector / recolector).
2. Las rutas `/collection/*`, sin alias de las viejas.
3. Los nombres `cluster_preprocessing` y `cluster_modeling`, y `preprocessing.sbatch` y `modeling.sbatch`.
4. Los nombres de clases: `RecolectorInterrumpido`, `RecolectorNoRegistrado`, `RECOLECTORES`.
5. Los dos casos de A7.
6. C2: lo que propongo dejar.
7. C3: componentes del frontend, ahora o en la fase 8.
8. El scope de commits `scrapers` → `collection`.
