# Plan de refactor por fases

Rama: `chore/refactor` · Fecha: 2026-11-15 · Revisado: 2026-11-16 (versión 2)

## Objetivo

Llevar el sistema a una estructura más estable y escalable, y hacerlo más eficiente, **sin cambiar ningún comportamiento**. Sale de una revisión de arquitectura (no de lógica) sobre unas 56.000 líneas en 240 archivos.

## Qué cambió en la versión 2

| Cambio | Dónde quedó |
|---|---|
| Se agrega: renombrar "scraping" a "recolección" (español) y "collection" (inglés) | Fase 1, parte A |
| Se agrega: mover los ejecutores standalone adentro de `cluster/` y renombrarlos | Fase 1, parte B |
| Se agrega: unificar archivos y orquestadores que nombran lo mismo de formas distintas | Fase 1, parte C |
| Se quita: A9, el esqueleto común de los orquestadores | Era la fase 8 anterior, pasos 1 y 2 |
| Se quita: A10, dependencias e infraestructura | Era la fase 8 anterior, pasos 3 y 4 |

Los renombres van primero, así las fases que parten `crud.py` y `main.py` crean sus módulos ya con los nombres definitivos. Por eso las demás fases se corren un número:

| Antes | Ahora | Fase |
|---|---|---|
| — | 1 | Nombres y ubicación (nueva) |
| 1 | 2 | Partir `crud.py` por dominio |
| 2 | 3 | Partir `api/main.py` en routers |
| 3 | 4 | Estados y reglas compartidas |
| 4 | 5 | Un solo alcance de run |
| 5 | 6 | Errores y transacciones de la API |
| 6 | 7 | Eficiencia en el backend |
| 7 | 8 | Frontend: cliente único y capa de datos |
| 8 | — | Orquestadores e infraestructura (quitada) |
| 9 | 9 | Opcional |

## Reglas del trabajo

1. **No se arregla nada.** Los bugs y comportamientos raros se anotan (ver "Rarezas") y se conservan tal cual, incluso cuando el refactor pasa por encima de ellos.
2. **Una fase a la vez.** No se empieza una fase sin cerrar y validar la anterior.
3. **Cada cambio se prueba antes y después.** Se corre la suite antes del cambio, se hace el cambio, se corre de nuevo y se compara. Tiene que dar exactamente lo mismo, incluidos los casos borde.
4. **Un commit por paso**, chico y reversible. Los movimientos de código van separados de cualquier otro cambio.
5. **Los contratos externos no cambian**: rutas, parámetros, códigos de estado y cuerpos de la API; nombres y firmas de `crud.*`; formato de los CSV, YAML, zip y fichas; esquema de la base (sin migraciones).
6. **Única excepción a la regla 5: los renombres de la fase 1.** Cambian nombres (rutas, carpetas, servicios, una función de `crud`), nunca lo que hacen. Cada uno sale de una tabla "nombre viejo → nombre nuevo" validada antes de tocar nada, y fuera de esa tabla no cambia ningún nombre.

## Cómo se verifica cada cambio

- **Suite de caracterización** (fase 0, completa): backend 1.173 tests y 4 `xfail`, frontend 475, contra una base MariaDB de prueba.
- **Referencias** (`backend/tests/referencias/`): el esquema OpenAPI, la superficie de `crud`, la forma de cada respuesta, el SQL del alcance de un run y la línea de base de consultas y tiempos.
- **Cambios de consultas**: además de la suite, se compara el resultado de la consulta vieja y la nueva sobre los mismos datos (mismas filas, mismo orden donde el orden está definido).
- **Movimientos de código**: se comprueba que todos los nombres públicos sigan importándose desde el mismo lugar.
- **Renombres** (fase 1): las referencias se regeneran y su diff tiene que mostrar solo los nombres de la tabla validada.
- **Rutina**: corrida rápida después de cada paso (`pytest -m "not lento"`) y las dos suites completas al cerrar cada fase.

---

## Fase 0 — Red de seguridad (validar y completar la suite de tests) — completa

Queda como registro. Los números de fase que nombra son los de la versión 2 del plan.

La rama ya trae una suite de tests (mergeada desde `feature/suite-de-tests.v2`): unos 600 tests de backend y 376 de frontend, con su propio entorno de Compose (`docker-compose.test.yml`), aislado de la base real. La fase 0 parte de esa suite: la deja corriendo, la valida y le agrega lo que las fases siguientes necesitan.

### Estado de la suite al 2026-11-16

- **No construye.** `backend/tests/Dockerfile` instala `api/requirements.txt` (que desde el 2 de noviembre fija `numpy==1.26.4`) junto con `py3langid==0.4.0` (que declara `numpy>=2.0`). La rama de tests se separó antes de ese cambio y el merge los dejó en conflicto. Hasta resolverlo no corre ningún test.
- **Nunca corrió contra el código actual.** La suite es del 3 de noviembre; desde entonces `main` sumó los endpoints de tópicos, la evolución y el modelo LLM de dos modelos.
- **La base de prueba no está preparada** en esta máquina: falta exportar el snapshot 2019 (id 7, 1.143.171 mensajes, unos 136 MB) e importarlo.
- **El merge trajo cambios de comportamiento en código de producción**, que pasan a ser la línea de base: el sandbox de preprocesamiento ya incluye el último día del rango (era la rareza 1), `summarize_progress` cambió desde cuándo cuenta una fase, tres páginas del frontend muestran sus avisos después del `rerun`, Pipelines ya no manda la secuencia si falló el nombre, y seis migraciones corrigieron su `downgrade`.

### Avance al 2026-11-16 (fase 0 completa)

La imagen construye, la base de prueba tiene el snapshot 2019 y la suite corre completa: **backend 771 pasan y 4 `xfail`; frontend 470 pasan**. La primera corrida dio 16 fallas, todas clasificadas:

| Causa | Tests | Qué se hizo |
|---|---|---|
| El catálogo creció en `main` (8 modelos, 9 métodos de evaluación) | 4, más 8 que se salteaban | Se actualizaron los valores esperados |
| Los métodos `topic_embedding_*` necesitan un modelo de HuggingFace y los tests corren sin red | 4 | Encoder falso para toda la sesión (`conftest.py`) |
| Tópicos dibuja solo la pestaña abierta (commit `e895b73`) | 5 | Los tests abren la pestaña antes de mirar |
| Faltaban archivos en `lib/preprocessing/hardware/` | 2 | Se trajeron los archivos; los tests no cambiaron |
| BERTopic cargado de disco deja mensajes en -1 con `numpy 1.26.4` | 1 | `xfail`; anotado como rareza 10 |

**Estabilidad (0.4), hecha**: tres corridas completas con el mismo resultado, la tercera sobre una base de prueba recreada desde cero. La corrida sobre base limpia mostró que 8 tests de `frontend/tests/test_componentes.py` se salteaban: buscaban un run con exactamente 7 métodos terminados y pasaban solo con datos viejos. Ahora comparan contra el catálogo.

**Validación (0.5), hecha.**

**Cobertura que faltaba (0.6), hecha**: 148 tests nuevos de backend y 4 de frontend. Las 95 rutas de la API tienen al menos un test.

| Qué | Archivo | Tests |
|---|---|---|
| Los tres endpoints de tópicos de un run | `backend/tests/api/test_topicos_de_run.py` | 20 |
| `lib/topic_evolution` | `backend/tests/unit/test_topic_evolution.py` | 88 |
| Los cuatro endpoints de `/evolucion` | `backend/tests/api/test_evolucion.py` | 40 |
| Páginas Comparar y Evolución (dibujan, y avisan si la API se cae) | `frontend/tests/conftest.py` | 4 |

La suite queda en **backend 919 pasan y 4 `xfail`; frontend 474 pasan**. De Comparar y Evolución se prueba que dibujen; sus formularios no tienen tests propios como los de las demás páginas.

**Contratos completos (0.7), hechos**: 13 referencias en `backend/tests/referencias/` y 38 tests que comparan contra ellas (`backend/tests/api/test_contratos.py`, `backend/tests/unit/test_referencias.py`): el esquema OpenAPI, los conteos y estadísticas del corpus con cada filtro, los catálogos, la forma (claves y tipos) de cada endpoint de lectura y la superficie de `crud` (cada función con su firma). Otro test recorre el backend y comprueba que todo `crud.<nombre>` que se usa exista. Cómo se regeneran: `backend/tests/README.md`, "Referencias". La suite queda en **backend 957 pasan y 4 `xfail`**.

**Caminos de error (0.8), hechos**: 105 tests en `backend/tests/api/test_caminos_de_error.py`. Para 31 endpoints de escritura se fuerza la falla de su llamada a `crud` con tres excepciones (un corte inesperado, un `ValueError` y un `LookupError`) y se fija el código y el detalle de cada una; lo que un endpoint no atrapa también queda fijado. Para las 8 altas, se hace fallar el commit y se comprueba que conteste 400 y que no quede nada escrito. La tabla de casos de ese archivo es el contrato de la fase 6. La suite queda en **backend 1.062 pasan y 4 `xfail`**.

**Alcance de un run (0.9), hecho**: 98 tests en `backend/tests/db/test_alcance_de_run.py`. Para 17 combinaciones de snapshot, fechas, idioma, confianza y foros comparan contra una consulta escrita a mano (que no usa `crud`) lo que dan `mensajes_para_run`, `mensajes_limpios_para_run`, el CSV que va al cluster, la cobertura, `/mensajes/conteo` y `contar_ids_en_alcance`. Hoy los seis coinciden en todas. El SQL de las cuatro consultas quedó en `backend/tests/referencias/alcance_sql.json`. La suite queda en **backend 1.160 pasan y 4 `xfail`** (5 minutos y medio).

**Medición para la fase 7 (0.10), hecha**: `backend/tests/db/test_mediciones.py` anota cuántas consultas y cuánto tiempo le cuesta a la base cada pedido que se quiere optimizar, sin afirmar nada. La medición de hoy quedó en `backend/tests/referencias/linea_de_base_fase6.json`.

**Rarezas fijadas (0.11), hecho**: `backend/tests/api/test_rarezas.py` (8 tests, rarezas 2 a 5) y uno en `frontend/tests/test_dashboard.py` (rareza 6). Las demás ya tenían su test o no se pueden observar desde afuera.

**La fase 0 está completa.** La suite queda en **backend 1.173 pasan y 4 `xfail`** (5 minutos y medio) y **frontend 475 pasan** (5 minutos). Rutina para las fases siguientes: corrida rápida después de cada paso (`pytest -m "not lento"`) y las dos suites completas al cerrar cada fase.

### Qué cubre y qué no

Cubre 86 de las 95 rutas de la API, `crud` (estadísticas, ventana, fichas, guardado de resultados), los dos orquestadores, los ejecutores standalone, los scrapers con fuentes simuladas, los siete modelos (los pesados con dobles), las migraciones y 11 de las 13 páginas del frontend.

No cubre:

- `GET /runs/{id}/topicos/{id_dt}/mensajes`, `/topicos/relaciones` y `/topicos/por-dia`.
- Los cuatro endpoints de `/evolucion` y toda `lib/topic_evolution`.
- Las páginas Comparar y Evolución.
- Los `except Exception` de 26 endpoints (a propósito, según su README): justo lo que toca la fase 6.

Límites como red de seguridad para un refactor:

- **Comprueba invariantes, no respuestas completas.** Casi todo es "la suma coincide", un código de estado o un fragmento del mensaje. Un campo que cambia de nombre o de tipo en `GET /runs` puede pasar sin que nada falle.
- **Está acoplada a la estructura actual** en unos 15 puntos: parchea `main.crud.<función>`, `main.MODELOS_DIR`, `main.joblog`, `crud.local_user_name` y `crud.random.sample`; importa `main._inicio_del_manifiesto` y seis funciones privadas de `crud`; y usa una sesión falsa (`SinFilas`) que depende de qué llamadas hace cada función por dentro. Las fases 2, 3 y 7 mueven exactamente eso.
- **Tiene estado.** Lo que crean los tests queda en la base de prueba, y varios dependen de catálogos fijos (6 redes, 7 métodos, snapshot 7, nombres de módulos).
- **Depende de la hora.** Los del orquestador de scraping se saltean entre las 21:55 y las 00:35.
- **Tres aserciones flojas**: `test_conteo_con_foros` (`>= 0`), `test_importar_un_archivo_roto_da_400` (acepta 400 o 409) y `test_cada_pagina_avisa_si_la_api_no_responde` (acepta cualquier texto con "conectar").

### Pasos

**0.1 — Que la imagen construya.** Instalar `py3langid` sin dependencias en la imagen de tests, para quedar con `numpy 1.26.4`, la misma versión que usan la API y el orquestador de procesamiento. Probado a mano: `py3langid` importa y clasifica con esa versión. La alternativa (sacar el pin de numpy de la imagen de tests) deja a los modelos corriendo con numpy 2, distinto de producción.

**0.2 — Preparar la base de prueba.** Exportar el snapshot 7 desde la base real (solo lectura) y correr `backend/tests/preparar_base.sh`.

**0.3 — Primera corrida completa y clasificación.** Backend y frontend, con coverage. Cada test que falle se clasifica en una de tres:

| Caso | Qué se hace |
|---|---|
| El test quedó viejo frente a un cambio intencional de `main` | Se actualiza el test, en un commit aparte que dice qué cambió |
| Falla por el entorno (datos, hora, catálogo) | Se corrige el entorno o la fixture |
| Muestra un bug real | No se arregla: `xfail(strict=True)` con el motivo, y se anota en "Rarezas" |

Ningún test se modifica para que pase sin dejar escrito por qué.

**0.4 — Estabilidad.** Dos corridas completas seguidas con el mismo resultado, y una tercera sobre una base recién preparada, para descartar que dependa de lo que dejó la anterior.

**0.5 — Validación.** Se revisa la lista de tests modificados, los `xfail` y el reporte de coverage antes de seguir.

**0.6 — Completar lo que no se cubre.**

1. Los tres endpoints de tópicos, sobre `run_terminado`: forma de la respuesta, los tres órdenes, el rango de fechas, el 404 de un tópico ajeno y el 422 de fechas invertidas.
2. `lib/topic_evolution` con tests unitarios (ventanas, similitud, vínculos, `palabras_de`) y los cuatro endpoints de `/evolucion`, con una serie chica de dos ventanas.
3. Las páginas Comparar y Evolución en la lista de páginas del frontend.

**0.7 — Contratos completos.**

1. El esquema OpenAPI guardado como archivo de referencia: detecta cualquier ruta, parámetro o código que cambie (fases 3 y 6).
2. Para cada endpoint de lectura, la respuesta completa guardada sobre datos fijos, con ids y fechas normalizados (fases 3, 4 y 7).
3. La lista de nombres públicos de `crud` con sus firmas (fase 2).

**0.8 — Caminos de error (fase 6).** Un test parametrizado por endpoint de escritura que fuerza la falla de su llamada a `crud` y fija el código, el detalle y que no quede nada escrito.

**0.9 — Alcance de un run (fase 5).** Para cada combinación de snapshot, fechas, idioma, confianza y foros: que `mensajes_para_run`, `mensajes_limpios_para_run`, el CSV exportado, el conteo y la cobertura den el mismo conjunto de `id_m`. Más el SQL generado por cada función, guardado como referencia.

**0.10 — Medición para la fase 7.** Un contador de consultas por pedido y un cronómetro, que registran sin afirmar nada. Se guarda la medición actual de `GET /runs`, `/model-instances`, `/evolucion/series`, `/runs/{id}/progress`, la cobertura y el preprocesamiento por lotes.

**0.11 — Rarezas fijadas.** Un test por cada rareza de la lista, marcado como "rareza conocida", que documenta el comportamiento actual.

**0.12 — Acoplamiento a la estructura.** No se toca ahora. Queda la lista de los 15 puntos y la regla para las fases 2 y 3: los nombres que los tests parchean o importan tienen que seguir existiendo en el mismo lugar. Donde eso no alcance (por ejemplo, `crud.local_user_name` parcheado para una función que después vive en otro módulo), el test se cambia en un commit previo y se demuestra verde contra el código viejo antes de mover nada.

**0.13 — Rutina de trabajo.** Corrida rápida (`-m "not lento"`, sin migraciones) después de cada paso; corrida completa de backend y frontend al cerrar cada fase; procedimiento para volver la base de prueba a cero.

**Terminado cuando**: la imagen construye; la suite completa pasa tres veces seguidas (una sobre base limpia) sin tocar código de producción; las 95 rutas tienen al menos un test; los archivos de referencia de 0.7 a 0.10 están guardados; y la lista de tests modificados y de `xfail` está validada.

---

## Fase 1 — Nombres y ubicación — hecha

### Cierre al 2026-11-16

Hecha según [INVENTARIO_NOMBRES.md](INVENTARIO_NOMBRES.md), en cuatro commits (dos de código, dos de documentación). Después de cada parte corrieron las dos suites completas, con el mismo resultado que la línea de base: **backend 1.173 pasan y 4 `xfail`; frontend 475 pasan**. El diff de las referencias es sólo de nombres: las 7 rutas y `config_de_recoleccion` en la parte A, cinco descripciones en la parte B. La imagen del orquestador de recolección construye e importa `lib.collectors`. Ningún enlace entre README quedó roto.

Se trabajó en un worktree aparte (`.claude/worktrees/fase1`) porque el stack real monta por ruta las carpetas que se renombran: hacerlo en el checkout principal le habría cortado el recolector y la página en vivo. La rama se pasó a `chore/refactor` el mismo día, con nada corriendo, y el stack se reinició enseguida. Lo que hay que hacer fuera del código al mergear a `main` está en [ACTUALIZACION.md](ACTUALIZACION.md), que se va completando fase por fase.

Tres desvíos de lo planeado:

- **El paso 1.2 no se hizo.** Proponía que los tests leyeran los nombres de una constante antes de renombrar. Los cambios en los tests fueron sustituciones de nombres de la tabla y nada más, así que se hicieron junto con el código.
- **Un commit por parte, no por fila.** Las filas de una misma parte no se sostienen solas: mover `lib/scrapers` sin tocar sus imports no corre.
- **Textos de los ejecutores que no estaban en la tabla.** Además de la documentación, decían "standalone" los correos de inicio y fin, una línea de log, la ayuda de `--help` y varios docstrings. Pasaron a "del cluster".

Un cambio más, pedido después: `cluster_preprocessing/nombres.py` usaba `"standalone"` como nombre del archivo de log cuando el pipeline no trae nombre; ahora usa `"cluster"`. Los logs ya escritos no se tocan.

Otro, pedido después de la fase 9 (2026-11-29): la métrica de `assignment_coverage` pasa de "lift" a "concentración", y la normalizada, a "concentración ajustada". Cambia sólo el texto (pantallas, guías, README, comentarios y la descripción del método en la base); los campos `lift`, `lift_max` y `lift_normalized`, los identificadores del código y la columna `lift_crudo` del CSV de Comparar quedan. La tabla validada está en [INVENTARIO_CONCENTRACION.md](INVENTARIO_CONCENTRACION.md), y el paso de despliegue, en [ACTUALIZACION.md](ACTUALIZACION.md) (paso 9).

Las únicas apariciones de "scraping" y "standalone" que quedan son las dos migraciones de Alembic ya aplicadas.

Es la única fase que cambia contratos, y solo en sus nombres. Va primero para que el diff de las referencias sea de nombres y nada más, sobre un código que todavía no se movió.

### Paso 1.1 — Inventario validado

**Hecho, a validar**: la tabla completa está en [INVENTARIO_NOMBRES.md](INVENTARIO_NOMBRES.md). Donde difiera de las tablas de abajo, vale el inventario.

Antes de renombrar nada se arma la tabla completa "nombre viejo → nombre nuevo" (carpetas, archivos, servicios, rutas, funciones, áreas de log, textos de interfaz) y se valida. Lo que sigue es la propuesta de partida, relevada sobre el código actual; el inventario la completa con cada identificador.

### Parte A — De "scraping" a "recolección" / "collection"

Criterio: **collection** en carpetas, servicios, rutas y nombres en inglés; **recolección** en identificadores en español, textos de la interfaz, documentación y nombres de tests. El que recolecta pasa de "scraper" a **collector** / **recolector**. Hoy "scrap" aparece en 94 archivos.

| Qué | Hoy | Propuesto |
|---|---|---|
| Orquestador | `backend/orchestrators/scraping/` | `backend/orchestrators/collection/` |
| Librería | `backend/lib/scrapers/` | `backend/lib/collectors/` |
| Servicio y contenedor de Compose | `scraping_orchestrator` | `collection_orchestrator` |
| Rutas de la API (7) | `/scraping/config`, `/scraping/config/anio`, `/scraping/cobertura`, `/scraping/foros`, `/scraping/foros/{id_f}` | `/collection/...` |
| Función de `crud` y del endpoint | `config_de_scraping` | `config_de_recoleccion` |
| Área de logs (`joblog`) | `scraping` | `collection` |
| Página del frontend (y su URL) | `pages/Scraping.py` | `pages/Recoleccion.py` |
| Tests de backend | `test_scheduler_y_scraping.py`, `test_orquestador_scraping.py`, `test_scrapers_*.py` (6) | `test_scheduler_y_recoleccion.py`, `test_orquestador_recoleccion.py`, `test_recolectores_*.py` |
| Tests de frontend | `test_formularios_scraping.py` | `test_formularios_recoleccion.py` |
| Scope de commits (`commitlint.config.js`) | `scrapers` | `collection` |
| Textos, comentarios y README | "scraping", "scraper" | "recolección", "recolector" |

Tres puntos de esta parte tienen un costo fuera del código:

- **Rutas de la API**: cambian para cualquier cliente externo. El frontend se actualiza en el mismo commit. No se dejan alias de las rutas viejas, salvo que se pida.
- **Área de logs**: los logs ya escritos están en el volumen `logs`, bajo `scraping/`. Hay que mover esa carpeta a `collection/` al desplegar; si no, el historial de corridas deja de verse en la página.
- **Clave `anio_inicio_scraping` de la tabla `config`**: el inventario mostró que ya no existe (la migración `80687380337a` la borró). No hay nada que renombrar ni que decidir.

Tampoco se tocan las migraciones de Alembic ya aplicadas, que nombran "scraping" en sus comentarios: son historia.

### Parte B — Los ejecutores del cluster adentro de `cluster/`

| Qué | Hoy | Propuesto |
|---|---|---|
| Ejecutor de preprocesamiento | `backend/orchestrators/processing_standalone/` | `backend/orchestrators/cluster/cluster_preprocessing/` |
| Ejecutor de modelos | `backend/orchestrators/modeling_standalone/` | `backend/orchestrators/cluster/cluster_modeling/` |
| Áreas de logs | `processing_standalone`, `modeling_standalone` | `cluster_preprocessing`, `cluster_modeling` |
| Tests | `test_processing_standalone.py`, `test_modeling_standalone.py` | `test_cluster_preprocessing.py`, `test_cluster_modeling.py` |
| En la documentación | "ejecutor standalone" | "ejecutor del cluster" |

**Sobre los nombres**: recomiendo los que propusiste, `cluster_preprocessing` y `cluster_modeling`. La alternativa más corta (`cluster/preprocessing/` y `cluster/modeling/`) repite menos, pero el nombre de la carpeta también es el área de logs y lo que aparece en los mensajes, y `preprocessing` a secas se confunde con `lib/preprocessing` al buscar y al importar. Con el prefijo, el nombre se entiende solo donde sea que aparezca.

Qué hay que ajustar además de mover:

- Los `run.sh` de los dos ejecutores calculan la raíz de `backend/` contando niveles hacia arriba: pasa de dos a tres.
- `preprocesar.sbatch` y `modelo.sbatch` los llaman por ruta, y sus `run.sh` cargan `correo.sh` y `entorno.sh` por ruta relativa.
- `.gitignore`, `backend/.coveragerc`, y las fixtures de `backend/tests/conftest.py` y `e2e/test_cluster.py` que los cargan por nombre de carpeta.
- **Dos mensajes de error de la API** nombran las carpetas (`"la salida de orchestrators/processing_standalone"`, `"resultado de modeling_standalone"`). El texto cambia al nombre nuevo; es el único cambio visible en una respuesta, y va en la tabla del paso 1.1.
- **En ClusterUY**: el repo se actualiza allá en el mismo momento, sin tareas en curso. Las carpetas `.cache/`, `.venv/` y `logs/` que `run.sh --setup` dejó adentro de `processing_standalone/` no están en git: se mueven a mano o se vuelve a correr el setup.

`lanzar.sh` no cambia de lugar, así que el comando que arma el frontend para el cluster queda igual.

### Parte C — Un solo nombre para cada cosa

Dónde hoy la misma cosa tiene nombres distintos, y qué propongo:

| Concepto | Nombres que conviven hoy | Propuesta |
|---|---|---|
| Recolección | `orchestrators/scraping`, `lib/scrapers`, `/scraping/*`, página "Scraping" | Resuelto por la parte A |
| Preprocesamiento en el cluster | `processing_standalone` (que solo preprocesa), `preprocesar.sbatch`, `lib/preprocessing` | Parte B, más `preprocesar.sbatch` → `preprocessing.sbatch` |
| Modelos en el cluster | `modeling_standalone`, `modelo.sbatch` | Parte B, más `modelo.sbatch` → `modeling.sbatch` |
| "processing" | El orquestador local (preprocesa, modela y evalúa) y, hasta hoy, también el ejecutor que solo preprocesa | Después de la parte B queda con un solo significado: el orquestador local. `orchestrators/processing/` no se renombra |
| Calendario de recolección | Rutas `/scheduler/*`, tabla `schedule`, mezclado con `/scraping/*` en el mismo test y la misma página | No se renombra: nombra otra cosa (cuándo se recolecta, no qué). Queda escrito en el README de la API |
| Componentes del frontend | Páginas en español (`Tareas.py`, `Comparar.py`) y sus componentes en inglés (`tasks.py`, `comparison.py`, `comparison_guide.py`, `sources.py`, `language.py`) junto a otros en español (`evolucion.py`, `tendencias.py`, `grilla.py`) | A decidir en el inventario: o todos en español como las páginas, o se deja. Ver "Pendiente de decidir" |
| Modelos de tópicos | `lib/nlp_processor`, `cluster_modeling`, scope de commits `nlp` | **No renombrar `lib/nlp_processor`**: los modelos ya entrenados guardan la ruta de sus clases y dejarían de cargar |
| Tarea / run | La interfaz dice "tarea"; el código, la base y la API dicen `run` | No se renombra: es el par interfaz/código, parejo en todo el sistema. Se anota en un glosario |

El paso 1.1 puede sumar filas a esta tabla; ninguna se ejecuta sin validar.

### Pasos

1. **1.1** Inventario completo y validación de la tabla.
2. **1.2** Tests primero: los tests que nombran carpetas, rutas o funciones a renombrar pasan a leer el nombre de una sola constante, y se demuestran verdes contra el código actual.
3. **1.3** Parte A, un commit por fila de la tabla (`git mv` para conservar la historia; el contenido que cambia va en el mismo commit solo si sin él no importa).
4. **1.4** Parte B, igual.
5. **1.5** Parte C, lo que se haya validado.
6. **1.6** Documentación: los README, `.env.example`, comentarios de Compose y el mapa de carpetas del README raíz.
7. **1.7** Regenerar las referencias (`openapi.json`, `superficie_de_crud.json`) y revisar el diff. De paso, `linea_de_base_fase6.json` pasa a `linea_de_base_eficiencia.json` y las menciones a números de fase en los tests y su README se ajustan a esta numeración.
8. **1.8** Búsqueda final: `scrap` y `standalone` no aparecen en el repo fuera de la lista de excepciones (migraciones aplicadas, la clave de `config` si se conserva, y la historia de este plan).

**Verificación**: las dos suites completas; el diff de las referencias muestra solo nombres de la tabla; `docker compose config` y reconstrucción de las imágenes de la API, los dos orquestadores y el frontend; el test de punta a punta del cluster (`e2e/test_cluster.py`) con las carpetas nuevas; la búsqueda del paso 1.8.
**Al desplegar** (lo hacés vos, no forma parte de los commits): `docker compose up -d --remove-orphans` para sacar el contenedor `scraping_orchestrator` viejo; mover `scraping/` a `collection/` en el volumen `logs`; actualizar el repo en ClusterUY.
**Riesgo**: medio. No cambia lógica, pero toca muchos archivos y tres cosas que viven fuera del repo (el volumen de logs, el contenedor viejo y la copia del cluster).

---

## Fase 2 — Partir `crud.py` por dominio — hecha

### Cierre al 2026-11-16

`backend/lib/db_manager/crud.py` es ahora el paquete `crud/`, con 22 módulos (el más grande, `mensajes_lectura.py`, tiene 530 líneas) y un `__init__.py` que re-exporta los 194 nombres, privados incluidos, más lo que el archivo original importaba de otro lado (`crud.random`, los modelos). Desde afuera no cambia nada: todo se sigue pidiendo como `crud.<nombre>`. La lista de módulos está en `backend/lib/db_manager/README.md`.

El corte lo hizo un script, moviendo bloques contiguos del archivo sin editarlos. Cómo se comprobó:

- **Mismo código**: las 194 definiciones tienen el mismo texto y el mismo árbol sintáctico que antes, y las 3.720 líneas no vacías del original están todas, en el mismo orden, repartidas en los módulos.
- **Mismos nombres**: `__init__.py` expone exactamente lo que `crud.py` tenía en su espacio de nombres, ni uno más ni uno menos.
- **Sin ciclos**: las dependencias entre dominios ya iban en un solo sentido, así que cada módulo importa lo que usa arriba de todo, sin trucos.
- **Suites completas**: backend 1.173 pasan y 4 `xfail`; frontend 475 pasan.

Lo único que cambió en una referencia: la firma de `reconciliar_mensajes` se imprime con la ruta del módulo de la clase que devuelve (`lib.db_manager.crud.mensajes_escritura.Reconciliacion` en vez de `lib.db_manager.crud.Reconciliacion`). Es la consecuencia de mover la clase; el nombre `crud.Reconciliacion` sigue existiendo.

Un solo test dependía de la estructura interna: reemplazaba `crud.local_user_name` para una llamada que `run_ficha` hace por dentro. Se adaptó en un commit previo, comprobado contra el `crud.py` sin partir.

Se trabajó en un worktree, como la fase 1. No agrega pasos de despliegue (ver [ACTUALIZACION.md](ACTUALIZACION.md)).

### Plan original

`backend/lib/db_manager/crud.py` tiene 4.490 líneas y unas 190 funciones de 20 dominios.

**Pasos**

1. Convertirlo en un paquete `crud/` con un módulo por dominio: corpus, redes y foros, hilos, mensajes (lectura, estadísticas, escritura), versiones y alcance de run, resultados de modelo, configuración y snapshots, preprocesamiento y pipelines, schedules, usuarios, modelos e instancias, runs, evaluaciones, fichas, resúmenes.
2. `crud/__init__.py` re-exporta todos los nombres actuales, incluidas constantes y los privados que se usan desde afuera.
3. Sin tocar una sola línea de las funciones: solo se mueven.
4. Los tests que parchean `crud.<función>` para una llamada interna de `crud` (por ejemplo `crud.local_user_name`) se adaptan en un commit previo, demostrado verde contra el código viejo.

**Verificación**: suite completa; `superficie_de_crud.json` idéntica; el test que comprueba que todo `crud.<nombre>` usado en el backend existe.
**Riesgo**: bajo.

---

## Fase 3 — Partir `api/main.py` en routers — hecha

### Cierre al 2026-11-16

`backend/api/main.py` pasó de 2.711 líneas a 48: crea la app y registra los routers. Los 91 endpoints están en 14 routers (`backend/api/routers/`), y lo que comparten, en cinco módulos: `schemas.py`, `serializadores.py`, `validaciones.py`, `alcance.py` y `dependencias.py`. El router más grande es `cluster.py`, con 553 líneas (seis endpoints largos). La tabla está en `backend/api/README.md`.

Cómo se comprobó:

- **Mismo código**: las 130 definiciones tienen el mismo texto que antes. En 91, la única diferencia es el decorador (`@app.get` pasa a `@router.get`).
- **Mismas rutas**: la tabla de rutas de la app tiene las mismas 99 entradas, con el mismo método, función, código de estado y etiquetas.
- **El orden no importa**: los routers cambian el orden de registro, pero ningún par de rutas puede atrapar el mismo pedido (se revisaron todos los pares con el mismo método), así que el orden no puede cambiar a qué endpoint llega un pedido.
- **Mismo contrato**: la referencia `openapi.json` no cambió ni una línea.
- **Sin nombres sueltos**: `pyflakes` no encuentra nombres sin definir ni imports de más en la API.
- **Suites completas**: backend 1.173 pasan y 4 `xfail`; frontend 475 pasan.

`get_db` quedó en un solo lugar; `evolucion.py` usa el compartido en vez de su copia. Es el único cambio que no es un movimiento, y son siete líneas.

Tres tests llegaban a lo interno de `main` (`main.crud`, `main.joblog`, `main.MODELOS_DIR`, `main._inicio_del_manifiesto`). Se adaptaron en un commit previo, comprobado contra el `main.py` sin partir.

Se quitaron 16 comentarios de título de sección (`# ── Endpoints de X ──`), que con un archivo por recurso ya no separaban nada. Los comentarios que explican algo se conservaron todos.

Se trabajó en un worktree. No agrega pasos de despliegue (ver [ACTUALIZACION.md](ACTUALIZACION.md)).

### Plan original

`backend/api/main.py` tiene 2.711 líneas y unos 95 endpoints.

**Pasos**

1. Un router por recurso: general, modelos, instancias, prompts, mensajes, scheduler, recolección (`collection`), snapshots, preprocesamiento (hoy partido en dos bloques), runs, evaluaciones, runs importados, tópicos de un run, cluster (exportar e importar).
2. Mover los schemas Pydantic a un módulo de schemas y los serializadores (`_run_a_dict` y similares) a otro.
3. Un solo `get_db` compartido (hoy está duplicado en `evolucion.py`).
4. `main.py` queda con la creación de la app y el registro de routers. Se conserva el orden de registro de rutas.

**Verificación**: suite de API; `openapi.json` idéntico (mismas rutas, parámetros y respuestas).
**Riesgo**: bajo.

---

## Fase 4 — Estados y reglas compartidas en un solo lugar — hecha

### Cierre al 2026-11-17

Hay un paquete nuevo, `backend/lib/dominio/`, que solo usa la librería estándar, con tres módulos: `estados.py`, `params_run.py` y `ejecucion.py`. Un commit por paso:

1. **Estados**: las 68 apariciones de `"READY"`, `"RUNNING"`, `"FINISHED"`, `"INTERRUPTED"` y `"ERROR"` en 12 archivos del backend pasan a ser las constantes. `ESTADOS_JOB` se define ahí y `models` lo importa. Comprobado comparando el árbol sintáctico de cada archivo antes y después: son iguales una vez que se vuelve a poner el texto en lugar de la constante.
2. **`params_r`**: las ocho claves se leen y se escriben con `params_run` en la API, `crud` y `topic_evolution`.
3. **`derivar_hilos`**: `deriva_hilos(unidad, derivar_hilos)` reemplaza a la copia de la API y a las dos líneas de `separar_config`. Se comprobó que da lo mismo que cada versión anterior para todas las combinaciones de valores.
4. **Modelos por `crud`**: los cinco accesos directos de la API a `Model` y `ModelInstance` pasan por tres funciones nuevas, `crud.obtener_modelo`, `crud.obtener_model_instance` y `crud.model_instances_por_nombre`, con la misma consulta.
5. **`topic_shared_threads`**: vive en `backend/lib/db_manager/hilos_compartidos.py`; `crud.topic_shared_threads` es la misma función.

Verificación: `pyflakes` sin nombres sueltos; la referencia `superficie_de_crud.json` solo suma las tres funciones nuevas y el resto de las referencias no cambia; backend 1.173 pasan y 4 `xfail`; frontend 475 pasan. La corrida completa del backend fue pasada la medianoche y salteó 6 tests del orquestador de recolección (1.167 pasan y 6 salteados); esos 6 se corrieron después, aparte, y pasan.

Lo que quedó distinto del plan, o afuera:

- **El frontend no se tocó.** Tiene los mismos estados escritos como texto en 12 archivos, pero corre en otro contenedor y no puede importar `lib/`. Queda para la fase 8.
- **`schemas.py` conserva un `Literal["READY"]`**: es una anotación de tipo, y con una constante adentro deja de ser válida para un verificador de tipos.
- **Los "17 archivos" del plan eran 12** en el backend (sin contar las migraciones, que no se tocan, ni el nivel `"ERROR"` de `joblog`, que es un nivel de log y no un estado).
- **`topic_shared_threads` sigue importando numpy adentro de la función**, y ahora también su consulta: como `crud` importa el módulo para dejar el alias, un import arriba rompería a los orquestadores (sin numpy) o cerraría un ciclo. Es la única línea que cambió en la función.
- **El test de la superficie de `crud`** ahora cuenta también lo que viene de `hilos_compartidos`, para que el alias siga vigilado.

Se trabajó en un worktree. Agrega una nota al paso del cluster (ver [ACTUALIZACION.md](ACTUALIZACION.md)).

### Plan original

**Pasos**

1. Módulo liviano (sin numpy) con las constantes de estado (`READY`, `RUNNING`, `FINISHED`, `ERROR`, `INTERRUPTED`), hoy escritas como texto en 17 archivos. Los valores no cambian.
2. Las claves de `params_r` (`fecha_inicio`, `fecha_fin`, `idiomas`, `prob_min`, `prob_max`, `foros`, `cluster`, `serie`) pasan a leerse con funciones de ese módulo.
3. La regla de `derivar_hilos`, hoy copiada en la API porque no puede importar `nlp_processor`, pasa a una función única que usan los dos lados.
4. La API deja de consultar modelos directo y pasa por `crud` (misma consulta, movida).
5. `topic_shared_threads` (cálculo con numpy) sale de `crud` a un módulo propio; `crud` mantiene un alias con el mismo nombre.

**Verificación**: suite completa.
**Riesgo**: bajo.

---

## Fase 5 — Un solo alcance de run — hecha

### Cierre al 2026-11-17

`crud.AlcanceDeRun` (`backend/lib/db_manager/crud/alcance.py`) es el único lugar que lee del run sus cinco filtros. Se usa de dos maneras: `aplicar(query)`, sobre una consulta que ya parte de `messages`, y `filtros()`, que los devuelve como argumentos con nombre. Un commit por reemplazo:

1. `mensajes_para_run` y `mensajes_limpios_para_run` reemplazan su bloque copiado de snapshot, fechas, idioma y foros por `AlcanceDeRun(run).aplicar(query)`.
2. `run_language_filters` y `run_forum_filter` leen del objeto. Conservan nombre, firma y lo que devuelven.
3. La API pide `AlcanceDeRun(run).filtros()` en los tres lugares donde armaba el alcance por su cuenta: la cobertura, el CSV del cluster y el control de los `id_m` que vuelven del cluster. `_fechas_de_run` desaparece.

Cómo se comprobó:

- **Mismo SQL**: se volcó el SQL de `mensajes_para_run`, de `mensajes_limpios_para_run` y de la consulta de conteo para 2.162 combinaciones de filtros (fechas, idiomas, confianza, foros, snapshot, incluidos los valores vacíos) antes de tocar nada, y de nuevo después de cada reemplazo. Dio idéntico las cinco veces.
- **Mismos mensajes sobre el corpus real**: un script de solo lectura (transacción `READ ONLY`, sin objetos en la sesión) calculó, con el código viejo y con el nuevo, los textos que ve el modelo, los pendientes de preprocesar, el CSV del cluster y la cobertura para 46 alcances: los 10 distintos que tienen los runs reales y 36 variantes con foros, confianza, idiomas y snapshots. Las dos salidas son iguales byte a byte.
- **Referencias**: `alcance_sql.json` no cambió ni un carácter. `superficie_de_crud.json` solo suma `AlcanceDeRun`. Las demás no cambian.
- **Suites completas**: backend 1.173 pasan y 4 `xfail` (en la corrida completa falló uno solo, el de la superficie de `crud`, por el nombre nuevo; pasa con la referencia regenerada); frontend 475 pasan.

Lo que quedó como estaba, a propósito:

- **Las dos formas del filtro de snapshot.** `aplicar` compara contra el valor ya leído (`run.snapshot_1.max_id_m_ss`) y las funciones que reciben `id_ss` usan una subconsulta. Dan los mismos mensajes, pero unificarlas cambiaría el SQL.
- **El orden de las condiciones** en cada consulta, por lo mismo.
- **`_filter_by_run_language` y `_filter_by_run_forums`**: ya no los usa nadie adentro de `crud`, pero son parte de su superficie y se conservan.
- **`cobertura_preprocesamiento`, `contar_ids_en_alcance` y `exportar_mensajes_filtrados`** siguen recibiendo los filtros sueltos, con la misma firma: los usan también endpoints que no parten de un run.

No apareció ninguna diferencia entre las tres implementaciones. Se trabajó en un worktree. No agrega pasos de despliegue (ver [ACTUALIZACION.md](ACTUALIZACION.md)).

### Plan original

El alcance (snapshot, fechas, idioma, confianza, foros) está implementado tres veces: `mensajes_para_run`, `mensajes_limpios_para_run` y la combinación que arma la API para el CSV del cluster. La equivalencia hoy se mantiene a mano.

**Pasos**

1. Crear un objeto de alcance que se construye desde un run y sabe aplicarse a una consulta sobre `messages`.
2. Reemplazar las tres implementaciones por ese objeto, de a una, comparando en cada paso.
3. Las funciones públicas conservan nombre, firma y lo que devuelven.

**Verificación**: suite, con los 98 tests de `test_alcance_de_run.py` (17 combinaciones de filtros contra una consulta escrita a mano) y el SQL de `alcance_sql.json`.
**Riesgo**: medio. Es el punto donde un error cambiaría qué mensajes entran a un run.

---

## Fase 6 — Errores y transacciones de la API — hecha

### Cierre al 2026-11-17

`errores_http` (`backend/api/errores.py`) reemplaza a los 32 bloques `try` que manejaban la transacción a mano. El endpoint hace su `commit` adentro del bloque, como antes, y le pasa la tabla de sus errores:

```python
with errores_http(db, {LookupError: 404, ValueError: 409}):
    crud.borrar_foro(db, id_f)
    db.commit()
    return {"mensaje": "Foro eliminado"}
```

Los 32 bloques tenían 13 formas distintas y todas entran en el ayudante con cuatro parámetros: la tabla de códigos, `pasa_http` (si un `HTTPException` de adentro sale tal cual), `otros` (el código de lo que no está en la tabla, 400, o None para que siga de largo) y `detalle`. Los routers quedaron con unas 170 líneas menos.

**Variante elegida: la amplia** (decisión del 2026-11-17). Es la única excepción deliberada a la regla de no cambiar comportamiento: `errores_http` hace `rollback` siempre, también en las ramas que antes no lo hacían. Son las de `LookupError` (6 endpoints), las de `HTTPException` (7 endpoints) y las excepciones que los dos endpoints de runs importados no atrapaban. No cambia ninguna respuesta ni ningún dato: la sesión de cada pedido se cierra al terminar, y cerrarla ya deshacía lo que no se había confirmado. Lo único distinto es el momento. Con esto la rareza 7 deja de existir.

Cómo se comprobó:

- **Conversión mecánica**: cada archivo es el anterior con cada `try` reemplazado por su `with`. Se comparó el árbol sintáctico del archivo viejo, ya transformado, contra el nuevo: iguales en los 32 bloques. El cuerpo de cada bloque no se tocó.
- **Caminos de error**: los 105 tests de `test_caminos_de_error.py` pasan sin cambios.
- **Referencias**: ninguna cambió, incluida `openapi.json`.
- **Suites completas**: backend 1.173 pasan y 4 `xfail`; frontend 475 pasan.

Lo que se conserva tal cual:

- **Rareza 2**: `POST /runs` sigue sin `pasa_http`, así que un `HTTPException` de adentro sale como 400 con el detalle aplanado.
- **Rareza 12**: los cuatro endpoints que no atrapan un error inesperado siguen contestando 500 (dos usan `otros=None`; los otros dos no tenían `try`). Y qué da 404 o 409 sigue dependiendo del endpoint: la tabla de cada uno es la que tenía.

Se trabajó en un worktree. No agrega pasos de despliegue (ver [ACTUALIZACION.md](ACTUALIZACION.md)).

### Plan original

Hay 31 `except Exception` que devuelven 400 y 49 `rollback` escritos a mano.

**Pasos**

1. La tabla de qué excepción da qué código en cada endpoint ya existe: es la tabla de casos de `test_caminos_de_error.py`.
2. Centralizar el patrón commit/rollback en un único ayudante, y la traducción de excepciones a códigos donde sea idéntica.
3. Los endpoints cuyo manejo es distinto del patrón se dejan como están (rareza 12).

**Verificación**: suite de API, con los 105 tests de caminos de error.
**Riesgo**: medio. Si un caso no encaja exacto en el patrón, no se toca.

---

## Fase 7 — Eficiencia en el backend — hecha en parte

### Cierre al 2026-11-25

Antes de tocar nada se midió cada punto sobre la base real (14,8 millones de mensajes, 300 runs, 2.086 evaluaciones), con todas las conexiones en solo lectura. La medición cambió el plan: se hicieron tres puntos y el resto quedó afuera. Uso que lo decide: runs de una semana, y series de muchas de ellas para ver la evolución en meses.

**Hechos** (un commit por punto, con su test):

- **7.1 Lotes del preprocesamiento.** Desde el segundo lote, la búsqueda filtra `id_m > último`. El costo cuadrático del plan existe pero es chico (en una semana con snapshot, el último lote tarda unos 100 ms más que el primero). Lo que pesaba era otra cosa: **sin snapshot**, la base recorre la tabla desde el primer mensaje en cada lote, de 3 s (una semana de 2020) a 18,6 s (una de 2025). Con el cambio, desde el segundo lote, 40 a 70 ms. Una serie de 52 semanas de 2024 sin snapshot pasa de unas 9,5 horas buscando lotes a unos 16 minutos. Con snapshot no cambia nada visible. Trae los mismos mensajes: el lote eran los primeros pendientes en orden y quedan todos guardados. Lo fija un test nuevo, que pasa con el bucle viejo y con el nuevo: la secuencia de lotes, también con versiones ya guardadas en el medio.
- **7.10 Análisis de evolución, solo la caché por run.** Lo leído de cada run en FINISHED (tópicos, asignaciones, conteo por fuente) queda en memoria (`lib/topic_evolution/cache.py`). Sobre la base real, el reporte es igual byte a byte al de la API anterior en 10 pedidos (series de 16 y 52 ventanas, con otros umbrales, sin filtro de ruido y con el método combinado). El re-análisis de 52 ventanas baja de 23 a 25 s a 3 a 5 s; el primero no cambia. No necesita tiempo de vencimiento: la clave incluye cuántas asignaciones tiene el run (`crud.contar_asignaciones`, nueva), porque la recolección puede borrar mensajes de un run terminado. Costo: hasta unos 300 MB más en la API con 60 runs guardados. La otra mitad del punto ("leer cada run una vez") no se hizo: la segunda lectura tarda 1,5 ms.
- **7.12 `/evaluations`** (punto nuevo). Tardaba de 0,5 a 1 s y el frontend lo pide cada 5 s (Comparar) y cada 10 s (Dashboard). Casi todo era traer y leer el resultado entero de las 2.086 evaluaciones (19 MB) para quedarse con `global` y `error`. Ahora los recorta la base con `JSON_EXTRACT` (`crud.list_all_evaluations_global`, nueva). Sobre la base real la respuesta es igual byte a byte y baja de unos 480 ms a unos 230 ms.

**No hechos**, con lo que se midió:

- **7.9 `/resumen`** (1,3 s): el frontend ya lo guarda entre 300 y 600 s en todas las páginas que lo usan. Una caché en la API no cambiaría lo que se ve.
- **7.11 Import de CSV**: necesita unas 10 veces el tamaño del archivo (101 MB para los 10,8 MB de una semana). Con runs de una semana no hace falta; un run de un año rondaría los 3,4 GB y probablemente tiraría la API. Queda anotado.
- **7.2 `/runs`** (5 consultas en la base real, no 15; 130 a 190 ms), **7.3 `/model-instances`** (180 a 250 ms), **7.6 mensajes al azar** (1,9 s en frío, 51 ms después), **7.7 cobertura** (100 ms para una semana): ganancias de décimas de segundo.
- **7.4 series, 7.5 log y progreso, 7.8 existencia**: tardan de 1 a 11 ms.

Verificación: los tests nuevos de cada punto; en las referencias, `superficie_de_crud.json` solo suma las dos funciones nuevas y las demás (incluida `openapi.json`) no cambian; backend 1.179 pasan (los 1.173 de antes y 6 nuevos) y 4 `xfail`; frontend 475 pasan.

Se trabajó en un worktree. No agrega pasos de despliegue (ver [ACTUALIZACION.md](ACTUALIZACION.md)).

### Plan original

Cada punto es un cambio independiente, con su comparación de resultados. Ordenados por impacto.

| # | Qué | Cambio |
|---|---|---|
| 7.1 | Preprocesamiento por lotes: cada lote repite la consulta desde el principio y vuelve a recorrer lo ya procesado (costo cuadrático) | Paginar por `id_m > último`; traer solo `id_m` y el texto |
| 7.2 | `GET /runs`: consultas extra por instancia y dos chequeos de disco por run; se pide cada 3 a 10 segundos | Precargar las relaciones que usa el serializador; un solo listado del directorio de modelos por pedido |
| 7.3 | `GET /model-instances`: carga todas las runs de cada instancia para saber cuál la entrenó | Traer solo la run de entrenamiento |
| 7.4 | `/evolucion/series`: trae todas las runs y filtra en Python | Filtrar en la consulta |
| 7.5 | `/runs/{id}/progress` y `/log`: releen el log entero en cada refresco | Caché por fecha de modificación y tamaño del archivo |
| 7.6 | Mensajes de un tópico al azar: `ORDER BY RAND()` con cuatro joins y texto | Elegir ids primero y traer el detalle después |
| 7.7 | Cobertura de preprocesamiento: dos conteos sobre el mismo alcance | Una sola consulta |
| 7.8 | Chequeos de existencia con `obtener_run` (cuatro joins) | Consulta por clave primaria |
| 7.9 | `/resumen`: cinco conteos sobre tablas de millones por llamada | Caché corta en la API |
| 7.10 | `/evolucion/analizar`: recalcula todo y lee cada run dos veces | Leer una vez; caché por runs y parámetros (las runs terminadas no cambian) |
| 7.11 | Import de CSV: el archivo entero en memoria tres veces | Lectura en flujo |

**Verificación**: suite; mismas filas antes y después; consultas y tiempos contra la línea de base (`linea_de_base_eficiencia.json`); tiempos medidos además sobre la base real (solo lectura) para 7.1, 7.2, 7.6 y 7.7.
**Lo que mostró la línea de base** (base de prueba, 235 runs y 191 instancias): `GET /runs` hace 15 consultas, 13 de ellas sobre `run` (el N+1 existe, pero solo para las tareas de inferencia); `GET /model-instances` hace una sola consulta y tarda 90 ms, así que 7.3 no saca consultas sino filas; `/evolucion/series` hace una consulta; el preprocesamiento por lotes no muestra a esta escala que un lote tarde más que el anterior, y hay que medirlo con el corpus real antes de darlo por cierto.
**Notas**: 7.6 cambia qué muestra al azar sale, no su distribución. 7.9 y 7.10 introducen un atraso acotado en los datos mostrados; el tiempo de caché se acuerda antes de implementarlos.
**Riesgo**: bajo a medio según el punto.

---

## Fase 8 — Frontend: cliente único y capa de datos — hecha en parte

### Cierre al 2026-11-27

Se hicieron los pasos 1, 2 y 7 y los dos pendientes de la fase 1 (estados como texto y componentes en inglés). Los pasos 4, 5 y 6 quedaron afuera antes de empezar, y el 3 al mirar el código. Un commit por cambio, con su test.

**Hechos**

- **1. Tests antes de tocar nada.** 10 de Evolución (vista previa, crear la serie, crear las ventanas que faltan, cargar una serie en Analizar, analizar con un reporte real de la API de prueba, los rechazos) y 7 de Comparar (comparar dos runs en todas las pestañas, encolar lo que falta, recalcular lo de versión vieja, un rechazo al encolar, un run que no carga, lo elegido desde otra página). Y la referencia `frontend/tests/referencias/pedidos.json` (`test_pedidos.py`): cada pedido al abrir cada una de las 13 páginas (función de `requests`, método, ruta, parámetros, tiempo de espera) y lo que muestra con cinco fallas de la API (sin conexión, vencida, error de red, respuesta que no es JSON, 422). Se grabó con el código de antes y no cambió en toda la fase.
- **2. Un solo cliente.** Los de `Mensajes.py` y `Pipelines.py` pasan a `components/api.py` como `leer` y `pedir`, con lo que hacía cada uno: 15 s de espera en vez de 10, el `detail` de un error tal cual viene y cualquier error de red atrapado (`pedir`, además, `{}` si una respuesta 2xx no trae JSON). La descarga completa de Mensajes usa `fetch_binario`, que suma `params`; un test nuevo fija sus 300 s y el streaming, y pasa con el código de antes y con el nuevo. Ver rareza 16.
- **7. Sin los `sys.path.insert`** de las 13 páginas. Streamlit 1.66 ya agrega la carpeta de `app.py` (`bootstrap._fix_sys_path`) y los tests corren con `PYTHONPATH=/frontend`. Cada insert sumaba una entrada más al `sys.path` en cada recarga. Se comprobó levantando un Streamlit con el código nuevo, sin `PYTHONPATH`, contra la API real: las 13 páginas cargan sin excepciones.
- **Estados.** Los 89 `"READY"`, `"FINISHED"` y demás de 11 archivos pasan a las constantes de `components/estados.py`, una copia de `lib/dominio/estados.py`. `backend/tests/unit/test_estados_del_frontend.py` compara las dos (el archivo llega montado desde `docker-compose.test.yml`). Sale `ui.ESTADOS`, que no usaba nadie. El `"ERROR"` de los niveles del log queda como texto. Ver rareza 17.
- **Componentes en castellano**, con los nombres del inventario de la fase 1: `tasks` → `tareas`, `comparison` → `comparar`, `comparison_guide` → `guia_comparar`, `metric_guide` → `guia_metricas`, `sources` → `fuentes`, `language` → `idioma`, `topic_map` → `mapa_topicos`, `topic_quality` → `calidad_topicos`. Las funciones de adentro conservan su nombre. Lo único visible: la ayuda de Tópicos que nombra `frontend/components/calidad_topicos.py`.

**No hechos**

- **3. Cargadores compartidos**: sin la caché del paso 4, cada uno sería `return fetch("/runs")`. Los 30 lugares que piden un catálogo tratan el error cada uno a su manera (`st.error`, `st.warning`, `[0] or []`), y Mensajes y Pipelines usan otro cliente. Reemplazarlos no saca código ni cambia ningún pedido.
- **4. Caché de catálogos**: agregaría comportamiento nuevo. Una caché que se vacía al crear, editar o borrar desde el frontend no se entera de lo que cambian los orquestadores (el estado de un run) ni de otra pestaña. Y se gana poco: en la fase 7, `/runs` tardaba de 130 a 190 ms y `/model-instances` de 180 a 250.
- **5. Tareas pide `/runs` una sola vez**: los dos paneles se refrescan cada uno a su ritmo (cada 5 s la cola, cada 3 s el log). Compartir el pedido cambia cuándo se actualiza cada uno.
- **6. Tópicos con un pedido a `/evaluations`**: medido contra la API real, elegir el run inicial tarda hoy 23 ms con un pedido (el run más nuevo ya tiene una evaluación terminada), y con `/evaluations` tardaría 279 ms. Solo gana en el peor caso, 20 pedidos (441 ms), que pasa mientras se evalúa una serie de 20 runs o más. Las dos formas eligen el mismo run en los 296 runs de la base real.

Verificación: los tests nuevos; frontend 571 (los 475 de antes y 96 nuevos: 17 de formularios, 78 de la referencia de pedidos y 1 de la descarga); backend 1.185 (6 nuevos) y 4 xfail; las 13 páginas en un Streamlit real.

Se trabajó en un worktree. No agrega pasos de despliegue (ver [ACTUALIZACION.md](ACTUALIZACION.md)).

### Plan original

**Pasos**

1. Antes de tocar nada: sumar tests de formularios a Comparar y Evolución, que hoy solo tienen la cobertura mínima (dibujan y avisan si la API se cae).
2. Un solo cliente HTTP en `components/api.py`; se eliminan los propios de `Mensajes.py` y `Pipelines.py` conservando sus tiempos de espera y mensajes de error.
3. Un módulo de cargadores compartidos para los catálogos (`/runs` se pide en 10 lugares, `/model-instances` en 8, `/snapshots`, `/models` y `/preprocessing/pipelines` en 6).
4. Caché de catálogos con invalidación al crear, editar o borrar.
5. En Tareas, los dos paneles que refrescan piden `/runs` una sola vez.
6. En Tópicos, reemplazar los hasta 20 pedidos seguidos por uno a `/evaluations`.
7. Quitar los `sys.path.insert` repetidos en 13 archivos.

**Verificación**: suite de frontend (475 tests más los del paso 1); comparación de los pedidos a la API antes y después.
**Riesgo**: bajo a medio.

---

## Fase 9 — Opcional, al final — hecha en parte

### Cierre al 2026-11-28

Se hizo solo el log nulo de los modelos. Lo demás quedó afuera antes de empezar.

**Hecho**: BDP (`_NullLog`), ETM y GSDMM (`_SinLog`) tenían cada uno una copia idéntica del log nulo de `models/base.py`. Ahora los tres usan `sin_log`, como LDA, BTM, BERTopic y el LLM. Un test nuevo fija que cada modelo creado sin `JobLog` usa ese mismo objeto. El log nunca se guarda en el artefacto, y se comprobó de tres formas, todo en solo lectura sobre el stack real:

- **Los 31 modelos guardados del stack real**, cargados con el código de antes y con el nuevo: mismo resultado en los 31 (clase, tópicos, log). Son 26 LLM, que ya usaban el log de `base.py`, y 5 que no cargan con ningún código (ver rareza 18). No hay guardados de BDP, ETM ni GSDMM que carguen, así que eso no alcanzaba.
- **Modelos chicos de LDA, BTM, GSDMM y BDP**, entrenados y guardados con el código de antes: con el nuevo cargan con los mismos tópicos, la misma inferencia y las mismas asignaciones. Lo único distinto es el nombre de la clase del log en BDP.
- **Al revés**: entrenados con el código nuevo, dan lo mismo que con el de antes, y el código de antes los carga igual. Sirve si hubiera que volver atrás.

ETM no entró en la comparación cruzada porque necesita vectores preentrenados que hay que bajar; su cambio es el mismo que el de GSDMM.

**No hechos**

- **La quinta copia**, `_SinLog` de `nlp_processor/embeddings/almacen.py`: importar el de `models.base` desde ahí cargaría el paquete `models` entero (su `__init__` importa los ocho modelos) cada vez que se usan los embeddings.
- **Guardado y carga en la clase base**: cada modelo guarda un estado distinto (pickle con campos propios, safetensors en BERTopic, un formato propio en ETM). Se sacaría poco código, y es lo único del refactor que puede romper los modelos ya entrenados.
- **Validación de parámetros**: los validadores de `lda.py` se repiten a su manera en otros modelos. Juntarlos exige que los mensajes de error queden idénticos, para poco beneficio.
- **Partir las páginas grandes del frontend**: solo ordena archivos largos, y es lo que menos se puede verificar.

Verificación: backend 1.184, 4 xfail y 6 salteados (5 tests nuevos). Los salteados son los de la rareza 14, que dependen de la hora: la suite corrió a las 22:30 y son del orquestador de recolección, que esta fase no toca. El frontend no cambia.

Se trabajó en un worktree. No agrega pasos de despliegue (ver [ACTUALIZACION.md](ACTUALIZACION.md)).

### Plan original

Son los dos puntos que menos se pueden verificar automáticamente. Se deciden cuando el resto esté cerrado.

- **Páginas grandes del frontend**: `Topicos.py` (2.046 líneas), `Modelos.py` (1.344), `Comparar.py` (1.292), `Evolucion.py` (1.100). Partir en un módulo por sección.
- **Modelos de tópicos**: subir a la clase base lo repetido (log nulo definido cuatro veces, validación de ids, guardado y carga). Mover clases puede romper la carga de modelos ya entrenados, así que cada paso se prueba cargando un modelo guardado de cada tipo.

---

## Fuera del plan

Quitados el 2026-11-16. Siguen siendo ciertos como observación del reporte, pero no se hacen en este refactor:

- **A9 — Esqueleto común de los orquestadores**: extraer el ciclo, la recuperación de corridas colgadas y el cierre que comparten los dos orquestadores, y lo que los dos ejecutores del cluster duplican de lectura de CSV y configuración.
- **A10 — Dependencias e infraestructura**: un archivo de versiones compartidas para los 11 `requirements.txt`, y fijar la versión de la imagen de MariaDB.

---

## Rarezas encontradas (se anotan, no se corrigen)

1. ~~**Sandbox de preprocesamiento**: la fecha de fin se comparaba como medianoche y dejaba afuera casi todo el último día.~~ Corregido por el merge de la suite de tests; ya no aplica.
2. **`POST /runs`**: el error "la instancia ya posee un entrenamiento" queda atrapado por el manejador genérico y sale con el detalle aplanado.
3. **Reintentar una run**: la documentación dice que solo acepta ERROR; el código también acepta INTERRUPTED. Como una tarea del cluster espera su resultado en INTERRUPTED, reintentarla la pasa a READY y el orquestador local la tomaría.
4. **Zip del modelo entrenado**: exige el manifiesto en la raíz, mientras que el import del resultado lo acepta dentro de una carpeta.
5. **`PATCH /preprocessing/modules`**: descarta los campos nulos, así que no se puede vaciar un campo; `PATCH /models` sí lo permite.
6. **Dashboard**: guarda en caché también los errores de la API, por 300 segundos.
7. ~~**Errores sin rollback** en algunos caminos (borrar run, cambiar estado de red). Parece inofensivo.~~ Dejó de existir en la fase 6: se eligió que `errores_http` haga `rollback` siempre (ver su cierre).
8. **Documentación vieja**: `get_session` habla de Flask; `exportar_run_yaml` dice que `nlp_processor` todavía no existe.
9. **Validación de fechas duplicada** en la exportación de mensajes; uso de `payload.dict()`, obsoleto.

10. **BERTopic cargado de disco, con `numpy 1.26.4`**: al inferir con un modelo ya entrenado deja mensajes sin tópico (-1), cuando debería asignar cada uno a su tópico más cercano. Con numpy 2 no pasa. `numpy 1.26.4` es la versión del orquestador de procesamiento, así que afecta a las inferencias reales. Encontrado al correr la suite con esa versión (2026-11-16); fijado con `xfail` en `backend/tests/unit/test_modelos_pesados.py`. No se resuelve en este refactor.
11. **Orden de las estadísticas con empates**: `/mensajes/estadisticas/por-idioma` ordena por cantidad, y entre idiomas con la misma cantidad el orden cambia de una consulta a la otra (la consulta no tiene desempate). Encontrado al guardar las referencias (2026-11-16); los tests comparan con los empates en un orden fijo.
12. **Endpoints que no atrapan un error inesperado**: casi todos los de escritura contestan 400 si la base falla, pero `POST /runs-importados`, `DELETE /runs-importados/{id}`, `POST /runs/{id}/interrupt` y `POST /evolucion/analizar` no tienen ese manejo y contestarían 500. Además, un `LookupError` da 404 sólo en 6 endpoints (en el resto sale como 400) y un `ValueError` da 409 en 11 y 400 en los demás. Fijado en `backend/tests/api/test_caminos_de_error.py` (2026-11-16).
13. **Documentación que dice que la API no tiene numpy**: lo dicen `backend/api/README.md`, `backend/lib/README.md` y decía un comentario de `routers/cluster.py`. Su `requirements.txt` fija `numpy==1.26.4`, que usan `topic_shared_threads` y `/evolucion/analizar`. Lo que la API no tiene es torch ni el resto de `nlp_processor`. Encontrado en la fase 4 (2026-11-17).
14. **Tests que dependen de la hora**: 6 tests de `backend/tests/db/test_orquestador_collection.py` se saltean si se corren entre las 21:55 y las 00:35, porque arman una franja de dos horas que ya empezó. La suite da entonces 1.167 y 6 salteados en vez de 1.173. Encontrado en la fase 4 (2026-11-17).
15. **Series y grillas sin snapshot por defecto**: en las dos, la primera opción del selector es «Corpus completo (sin snapshot)». Sin snapshot, el preprocesamiento local tardaba de 3 a 18 s por lote para una semana; desde la fase 7 eso queda solo en el primer lote de cada run, y la serie sigue sin ser reproducible. Encontrado en la fase 7 (2026-11-25).
16. **Tres formas de tratar los errores de la API en el frontend**: `fetch`, el cliente de casi todas las páginas, muestra legible el detalle de un 422, pero deja salir como excepción (la página se corta con la traza) un error de red que no sea de conexión, de tiempo de espera o HTTP, y una respuesta que no es JSON. `leer` (Mensajes) y `pedir` (Pipelines) atrapan todo eso, pero muestran el detalle de un 422 crudo, como lista de Pydantic. `fetch_binario` también lo muestra crudo; `subir_archivo`, legible. Fijado en `frontend/tests/referencias/pedidos.json`. Encontrado en la fase 8 (2026-11-27).
17. **Un estado que no existe**: Grid search cuenta como activas las tareas en `CREATED`, `READY` o `RUNNING`. `CREATED` no es un estado del backend, así que esa parte no cuenta nada. Encontrado en la fase 8 (2026-11-27).
18. **Modelos guardados que no cargan**: de los 31 archivos de `orchestrators/processing/modelos/` del stack real, `modelo_1`, `modelo_2` y `modelo_3` (BDP) no cargan porque les faltan campos que hoy se piden (`alpha`, `initial_topics`), `modelo_27` y `modelo_28` (LDA) no se reconocen como un `LDAModel` válido, y `modelo_303` y `modelo_304` son de instancias que ya no existen. Pasa igual con el código de `main`, así que es anterior al refactor: son artefactos de versiones viejas. Encontrado en la fase 9 (2026-11-28).

## Pendiente de decidir

De la fase 1:

- **Actualizar la copia de ClusterUY** (paso 5 de [ACTUALIZACION.md](ACTUALIZACION.md)): los `run.sh` y `.sbatch` nuevos no se ejecutaron allá todavía.

Para más adelante:

- Si el aviso de días sin cubrir, que no aparece en las series irregulares de Evolución, es intencional o va a "Rarezas".
