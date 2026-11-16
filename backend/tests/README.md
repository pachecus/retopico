# tests

[← Volver al índice](../../README.md#mapa-de-la-documentación)

Tests con pytest de la API y de las librerías de `lib/`. Corren contra una
**base de prueba aparte**, con una copia del snapshot 2019, así que no tocan la
base con la que se experimenta.

## Cómo está armado

```
docker-compose.test.yml      proyecto de Compose aparte ("uy-tests")
├── db_test   → mariadb_test  MariaDB de prueba, puerto 3307, volumen propio
└── tests                     pytest, con el código de backend/ en sólo lectura
```

No comparte contenedores, red ni volúmenes con `docker-compose.yml`. Además,
`conftest.py` corta la corrida si la conexión no apunta a `db_test` /
`social_media_test`: correr pytest dentro del contenedor `api`, o desde la
máquina con el `.env` real, no llega a ejecutar ningún test.

| Carpeta | Qué prueba | Necesita la base |
|---|---|---|
| `unit/` | Pasos de preprocesamiento y pipeline, métodos de evaluación, los siete modelos de tópicos (los pesados con dobles, ver abajo), el almacén de embeddings, los dos ejecutores del cluster (sus módulos y el script entero, con sus códigos de salida y la reanudación) y los adaptadores de recolectores: paginación, ventana, marcas y cortes de cada red. | No |
| `db/` | Que el snapshot esté completo, que los catálogos de la base coincidan con lo que hay en código, una corrida de recolección entera por cada red con la fuente simulada, y el orquestador de recolección: las tres salidas del contrato (FINISHED, INTERRUPTED, ERROR), el ciclo con el recolector real y la parada al arrancar con una corrida colgada. `test_crud_casos_borde.py` cubre las estadísticas con filtros, la ventana del corpus y las fichas. | Sí |
| `api/` | Todos los endpoints de la API, con el `TestClient` de FastAPI (sin levantar el servidor). `test_importaciones.py` cubre lo que vuelve del cluster, y `test_casos_borde.py`, los rechazos y los 404. | Sí |
| `migraciones/` | Que las migraciones de Alembic suban desde cero, que cada una baje y vuelva a subir sola, que `models.py` coincida con la última (`alembic check`), y que con datos en todas las tablas se pueda bajar y volver a subir. Corre contra `db_migraciones`, nunca contra la base de prueba. | Sí (la suya) |
| `e2e/` | Un run entero con el orquestador de procesamiento real (preprocesa, entrena LDA y evalúa), y la misma tarea por el camino del cluster: exportar, correr los dos ejecutores del cluster e importar. Compara que los dos caminos den lo mismo. Todo sobre los mensajes de un foro en un día del 2019. | Sí |

## Ponerlo en marcha (una vez)

1. Construí la imagen del orquestador de procesamiento, de la que parte la de
   los tests: `docker compose build processing_orchestrator`.
2. Exportá el snapshot 2019 desde tu base. **Sólo lee**:

   ```bash
   docker exec api sh -c 'cd /app && python -m lib.db_manager.corpus_io exportar --snapshot 7'
   ```

   El `.zip` (unos 136 MB) cae en `backend/lib/db_manager/exports/`, que git ignora.
3. Prepará la base de prueba, desde la raíz del repo y en bash (Git Bash en Windows):

   ```bash
   bash backend/tests/preparar_base.sh
   ```

   Levanta `mariadb_test`, corre `alembic upgrade head`, carga los catálogos con
   las consultas SQL de los README (pasos de preprocesamiento, modelos y métodos
   de evaluación) e importa el corpus con `corpus_io importar`. Tarda unos
   minutos la primera vez; después cada paso se saltea si ya está hecho.

## Correr los tests

```bash
docker compose -f docker-compose.test.yml run --rm tests
```

Todo tarda unos doce minutos. Algunas variantes:

```bash
docker compose -f docker-compose.test.yml run --rm tests pytest tests/unit
docker compose -f docker-compose.test.yml run --rm tests pytest -m "not lento"
docker compose -f docker-compose.test.yml run --rm tests pytest tests/api/test_runs.py -k ficha
```

Desde Git Bash, anteponé `MSYS_NO_PATHCONV=1` si pasás rutas que empiezan con `/`.

## Frontend

Sus tests están en `frontend/tests/` y corren en su propio contenedor, con las
versiones de `frontend/requirements.txt`, contra `api_test`: la API levantada
sobre la base de prueba. Necesitan la base preparada y, para los de calidad de
tópicos, algún run evaluado (los deja la suite del backend).

```bash
docker compose -f docker-compose.test.yml run --rm tests_frontend
```

| Archivo | Qué prueba |
|---|---|
| `test_componentes.py` | La lógica de `components/`: la grilla (leer valores, combinarlos, nombrarlos, sacar los zips del TAR de resultados), la calidad de tópicos y el Sankey con resultados reales de la API, los comandos del cluster, las fuentes, los colores de cada red, el punto de miles, el diagrama de flujo y las fichas de parámetros, y cómo `fetch` muestra los errores. |
| `test_paginas.py` | Cada página con `AppTest` de Streamlit, sin navegador: que dibuje sin errores con los datos del 2019, que muestre lo que corresponde y que avise si la API se cae. |
| `test_portada.py` | La portada (`app.py`): los cuatro números del corpus y la constelación de tópicos de la última corrida (tamaño, color por red, leyenda y tope de burbujas). |
| `test_dashboard.py` | El Dashboard: qué corre ahora, cada aviso de "Requiere atención" con su link, el último run de modelo, la comparación entre runs y la cobertura de cada pipeline. |
| `test_formularios_*.py` | Los formularios de cada página: lo que mandan a la API, sus validaciones, cómo muestran un rechazo y qué botones ofrecen según el estado. |

Las páginas se abren desde `app.py` con `switch_page`, como en el navegador:
abiertas directo, Streamlit las toma como punto de entrada y los links de la
barra lateral fallan. Las escrituras no llegan a la API: la fixture `api` las
intercepta y guarda qué se habría mandado. También simula lecturas
(`api.responder("GET", ruta, cuerpo)`), para los casos que los datos del 2019 no
tienen: una tarea en ERROR, un modelo con un parámetro de cada tipo, una API que
rechaza. Si la página relee después de escribir, hay que simular también lo que
cambia con `api.despues_de`: si no, se queda escribiendo y reejecutándose para
siempre.

Lo que conviene saber de `AppTest` (Streamlit 1.66):

- **`st.rerun` deja elementos viejos en el árbol:** lo que se dibujó antes del
  rerun sigue ahí hasta la corrida siguiente. Para comprobar que algo desapareció,
  llamá a `at.run()` otra vez o mirá `at.session_state`. Después de un rerun que
  limpia un formulario, `at.run()` puede fallar con un `KeyError` sobre un widget
  que ya no existe: ahí hay que mirar `at.session_state`.
- **Un `st.dialog` se vuelve a abrir sólo si se dispara su botón:** el navegador
  reejecuta únicamente el diálogo y `AppTest` corre la página entera. Hay que tocar
  en la misma corrida el botón que lo abre y el de adentro (`_en_dialogo` en
  `test_formularios_recoleccion.py`).
- **Lo cerrado no se arma:** una pestaña o un expander con `on_change="rerun"`
  dibuja su contenido sólo si está abierto (`.open`), y `AppTest` no tiene cómo
  hacer click en ellos. `abrir_bloque(at, key, valor)` los abre por su key: la
  etiqueta para una pestaña, `True` para un expander.
- **No deja tocar un widget deshabilitado:** si una casilla habilita un botón, el
  botón recién está habilitado en la corrida siguiente a tildarla.
- **Las etiquetas van sin el ícono:** `icon=` es aparte, así que un botón con
  `icon=":material/save:"` se busca como `"Guardar cambios"`. Si la etiqueta se
  repite (el botón que abre un diálogo y el de adentro), el de adentro es el que
  no tiene key.
- **No sabe subir archivos:** la fixture `archivo_subido` hace que `st.file_uploader`
  vuelva con uno elegido.
- **Las rutas relativas son contra el test:** `AppTest.from_file` resuelve contra
  el archivo que lo llama, por eso `conftest.py` usa la ruta absoluta de `app.py`.

Coverage del frontend, con su propia configuración (`frontend/.coveragerc`); el
reporte queda en `frontend/tests/cobertura/`:

```bash
docker compose -f docker-compose.test.yml run --rm tests_frontend sh -c "mkdir -p /tmp/coverage && coverage run -m pytest -q; coverage html; coverage report"
```

## Coverage

```bash
docker compose -f docker-compose.test.yml run --rm tests sh -c "mkdir -p /tmp/coverage && coverage run -m pytest -q; coverage combine -q; coverage html; coverage json; coverage report"
```

El reporte queda en `backend/tests/cobertura/` (git lo ignora): `html/index.html`
tiene cada archivo con las líneas sin cubrir resaltadas, y `coverage.json` lo
mismo para procesarlo. La configuración está en `backend/.coveragerc`: lista
cada carpeta por separado, para que también aparezca en 0% lo que ningún test
importa. Quedan fuera del reporte las herramientas de consola de `db_manager`
(`backup`, `corpus_io` y `menu`) y `backfill_idioma.py`. El frontend se mide aparte.

## Referencias

`tests/referencias/` guarda lo que la API y `crud` devolvían en un momento dado, para
notar un cambio que no se buscaba. Los tests que comparan contra ellas llevan la
marca `referencias` (`api/test_contratos.py`, `unit/test_referencias.py` y el último test de
`db/test_alcance_de_run.py`).

| Archivo | Qué fija | Cómo se compara |
|---|---|---|
| `openapi.json` | Cada ruta con su método, parámetros, cuerpo y códigos. | Valor exacto |
| `corpus_conteos.json`, `corpus_estadisticas.json`, `corpus_cargado.json` | Conteos y estadísticas sobre marzo de 2019 con cada filtro, y lo que trae el snapshot. | Valor exacto |
| `catalogos.json` | Las filas de modelos, métodos y módulos que cargan los README. | Valor exacto, fila por fila |
| `forma_*.json` | Las claves y los tipos de cada endpoint de lectura que depende de los runs. | Forma |
| `superficie_de_crud.json` | Cada función de `crud` con su firma y cada constante con su valor. | Valor exacto |
| `alcance_sql.json` | El SQL de las cuatro consultas que arman el alcance de un run, con cada combinación de filtros. | Valor exacto |

Por **forma** se comparan claves y tipos, sin los valores: un campo que desaparece,
aparece, cambia de nombre o de tipo falla; un valor distinto, un `null` o una lista
vacía, no. El detalle está en `tests/contratos.py`.

Si un test de estos falla y el cambio **no** se buscaba, es un bug. Si se buscaba, se
regeneran y se revisa el diff antes de copiarlas (el código está montado en sólo
lectura, así que las nuevas quedan en `tests/cobertura/referencias/`):

```bash
docker compose -f docker-compose.test.yml run --rm -e ACTUALIZAR_REFERENCIAS=1 tests pytest -m referencias
```

```bash
git diff --no-index backend/tests/referencias backend/tests/cobertura/referencias
```

```bash
cp backend/tests/cobertura/referencias/*.json backend/tests/referencias/
```

## Mediciones y rarezas

- **`db/test_mediciones.py`** (marca `medicion`) anota cuántas consultas y cuánto tiempo
  cuesta cada pedido que se quiere optimizar. No afirma nada: deja el resultado en
  `tests/cobertura/mediciones.json`, para compararlo con el de antes de optimizar
  (`tests/referencias/linea_de_base_eficiencia.json`). Con `-s` lo muestra en pantalla:

  ```bash
  docker compose -f docker-compose.test.yml run --rm tests pytest -m medicion -s
  ```

- **`api/test_rarezas.py`** fija comportamientos que llaman la atención y que no se
  corrigen por ahora (la lista está en `PLAN_REFACTOR.md`). Si uno falla, el
  comportamiento cambió: hay que decidir si fue queriendo.

## Qué tener en cuenta

- **Lo que crean los tests queda en la base de prueba.** Cada test usa nombres
  únicos y borra lo que puede, pero un run FINISHED con tópicos no se borra por
  la API: se van acumulando pipelines, instancias y runs de prueba. No afecta a
  los tests. Para empezar de cero hay que borrar el volumen `uy-tests_mariadb_test_data`
  (sólo el de prueba) y volver a correr `preparar_base.sh`.
- **`lib/preprocessing/hardware/` y `lib/prompts_llm/catalogo/` no se versionan.**
  Los tests que los necesitan se saltean si no están.
- **Lo que sólo pasa si falla la base no se fuerza:** el `except Exception` que repiten
  26 endpoints queda sin cubrir a propósito, igual que las funciones de `crud` que no
  usa nadie o que sólo usan `corpus_io` y `backfill_idioma`. Son casi todo lo que falta
  en `api/main.py` y `crud.py`.
- **Un test no deja módulos sin `modulo`:** los de `db/test_catalogos_y_corpus.py` revisan
  el catálogo entero, y uno así los rompe. Lo que se crea para probar eso se borra.
- **Los prompts se prueban sobre una copia del catálogo** (fixture
  `catalogo_de_prompts`): crear o borrar un prompt desde un test no toca el real.
- **Los modelos pesados se prueban con dobles** (`dobles.py`), sin bajar nada
  (los tests corren con `HF_HUB_OFFLINE=1`): BERTopic con un encoder de
  embeddings falso, el ETM con vectores de palabras chicos escritos en el
  momento, y el LLM con un generador falso que responde cada fase de cada
  estrategia. El corpus de prueba tiene dos temas que no comparten palabras, así
  que se puede comprobar que cada modelo los separa. Lo que no se prueba es la
  conexión real con HuggingFace y con la API de Gemini.
- **Los ejecutores del cluster se corren en otro proceso**, como en el cluster
  (`correr_script` en `conftest.py`). Sus módulos se importan con `modulos_de`,
  porque las dos carpetas tienen `config.py`, `csv_io.py` y `main.py` y en un
  mismo proceso se pisarían. Coverage también mide esos procesos, por eso
  hace falta el `coverage combine`; con versiones viejas medía sólo el primero
  (ver `requirements.txt`).
- **Los recolectores se prueban con la fuente simulada** (`fuentes_simuladas.py`): el
  HTML del foro o el JSON de la API armados a mano, reemplazando lo más abajo
  posible para que el cliente real haga su trabajo. `unit/test_collectors_texto.py`
  mira cómo se parsea cada fuente, `unit/test_collectors_foros.py` y
  `unit/test_collectors_apis.py` el recorrido de cada adaptador, y
  `db/test_collectors_redes.py` una corrida entera de cada red contra la base.
  **No se les pide limpiar el texto:** es una decisión que el recolector guarde todo
  lo que trae la fuente y que lo que no se use se saque en el preprocesamiento.
  Los mensajes que insertan esas corridas se borran al terminar: si quedaran, el
  snapshot 2019 dejaría de coincidir con su conteo. Por eso `preparar_base.sh`
  pone el autoincremento de `messages` por encima del corte del snapshot, como
  en la base real.
- **Las migraciones se prueban en una base aparte**, `db_migraciones`, que vive en
  memoria: bajarlas borra el esquema entero. Cada migración se prueba desde una
  base vacía, porque MariaDB no deshace un DDL que falla a mitad de camino. Si
  una corrida se corta y la base queda rara, se recrea con
  `docker compose -f docker-compose.test.yml up -d --force-recreate db_migraciones`.
- **El orquestador de recolección necesita una franja que entre en el día**: sus
  tests crean un schedule con la ventana de hace un minuto, así que entre las
  21:55 y las 00:35 se saltean (la franja de dos horas cruzaría la medianoche o
  el reset).
- **Lo que necesita SLURM no se prueba:** `run.sh`, `cluster/lanzar.sh` y los
  `.sbatch`. El test del cluster hace a mano lo mismo que encadena `lanzar.sh`.

## Agregar un test

- Un test que use la base lleva `pytestmark = pytest.mark.db`; uno que entrene
  modelos o recorra muchos mensajes, `@pytest.mark.lento`.
- Los fixtures compartidos están en `conftest.py`: `client` (la API),
  `session`, `snapshot_2019`, `dia_chico` (un foro en un día, de 50 a 600
  mensajes), `pipeline_limpieza`, `instancia_lda` y `run_terminado` (el run de
  punta a punta, que se corre una sola vez por sesión).
- Para crear algo con nombre, `nombre_unico("prefijo")`.
- Si un test descubre un bug que no se arregla en el momento, se marca con
  `@pytest.mark.xfail(strict=True, reason="...")`: la suite sigue verde y, el
  día que se arregle, el test falla para avisar que hay que sacar la marca.
