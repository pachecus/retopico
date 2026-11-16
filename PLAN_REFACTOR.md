# Plan de refactor por fases

Rama: `chore/refactor` · Fecha: 2026-11-15

## Objetivo

Llevar el sistema a una estructura más estable y escalable, y hacerlo más eficiente, **sin cambiar ningún comportamiento**. Sale de una revisión de arquitectura (no de lógica) sobre unas 56.000 líneas en 240 archivos.

## Reglas del trabajo

1. **No se arregla nada.** Los bugs y comportamientos raros se anotan (ver "Rarezas") y se conservan tal cual, incluso cuando el refactor pasa por encima de ellos.
2. **Una fase a la vez.** No se empieza una fase sin cerrar y validar la anterior.
3. **Cada cambio se prueba antes y después.** Se corre la suite antes del cambio, se hace el cambio, se corre de nuevo y se compara. Tiene que dar exactamente lo mismo, incluidos los casos borde.
4. **Un commit por paso**, chico y reversible. Los movimientos de código van separados de cualquier otro cambio.
5. **Los contratos externos no cambian**: rutas, parámetros, códigos de estado y cuerpos de la API; nombres y firmas de `crud.*`; formato de los CSV, YAML, zip y fichas; esquema de la base (sin migraciones).

## Cómo se verifica cada cambio

- **Suite de caracterización** (fase 0): fija el comportamiento actual de `crud` y de la API contra una base MariaDB de prueba.
- **Cambios de consultas**: además de la suite, se compara el resultado de la consulta vieja y la nueva sobre los mismos datos (mismas filas, mismo orden donde el orden está definido).
- **Movimientos de código**: se comprueba que todos los nombres públicos sigan importándose desde el mismo lugar.
- **Frontend**: no tiene tests de interfaz. Se verifica con una lista de chequeo manual por página y comparando los pedidos que hace a la API antes y después.

---

## Fase 0 — Red de seguridad (validar y completar la suite de tests)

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

**Caminos de error (0.8), hechos**: 105 tests en `backend/tests/api/test_caminos_de_error.py`. Para 31 endpoints de escritura se fuerza la falla de su llamada a `crud` con tres excepciones (un corte inesperado, un `ValueError` y un `LookupError`) y se fija el código y el detalle de cada una; lo que un endpoint no atrapa también queda fijado. Para las 8 altas, se hace fallar el commit y se comprueba que conteste 400 y que no quede nada escrito. La tabla de casos de ese archivo es el contrato de la fase 5. La suite queda en **backend 1.062 pasan y 4 `xfail`**.

**Alcance de un run (0.9), hecho**: 98 tests en `backend/tests/db/test_alcance_de_run.py`. Para 17 combinaciones de snapshot, fechas, idioma, confianza y foros comparan contra una consulta escrita a mano (que no usa `crud`) lo que dan `mensajes_para_run`, `mensajes_limpios_para_run`, el CSV que va al cluster, la cobertura, `/mensajes/conteo` y `contar_ids_en_alcance`. Hoy los seis coinciden en todas. El SQL de las cuatro consultas quedó en `backend/tests/referencias/alcance_sql.json`. La suite queda en **backend 1.160 pasan y 4 `xfail`** (5 minutos y medio).

**Medición para la fase 6 (0.10), hecha**: `backend/tests/db/test_mediciones.py` anota cuántas consultas y cuánto tiempo le cuesta a la base cada pedido que se quiere optimizar, sin afirmar nada. La medición de hoy quedó en `backend/tests/referencias/linea_de_base_fase6.json`.

**Rarezas fijadas (0.11), hecho**: `backend/tests/api/test_rarezas.py` (8 tests, rarezas 2 a 5) y uno en `frontend/tests/test_dashboard.py` (rareza 6). Las demás ya tenían su test o no se pueden observar desde afuera.

**La fase 0 está completa.** La suite queda en **backend 1.173 pasan y 4 `xfail`** (5 minutos y medio) y **frontend 475 pasan** (5 minutos). Rutina para las fases siguientes: corrida rápida después de cada paso (`pytest -m "not lento"`) y las dos suites completas al cerrar cada fase.

### Qué cubre y qué no

Cubre 86 de las 95 rutas de la API, `crud` (estadísticas, ventana, fichas, guardado de resultados), los dos orquestadores, los ejecutores standalone, los scrapers con fuentes simuladas, los siete modelos (los pesados con dobles), las migraciones y 11 de las 13 páginas del frontend.

No cubre:

- `GET /runs/{id}/topicos/{id_dt}/mensajes`, `/topicos/relaciones` y `/topicos/por-dia`.
- Los cuatro endpoints de `/evolucion` y toda `lib/topic_evolution`.
- Las páginas Comparar y Evolución.
- Los `except Exception` de 26 endpoints (a propósito, según su README): justo lo que toca la fase 5.

Límites como red de seguridad para un refactor:

- **Comprueba invariantes, no respuestas completas.** Casi todo es "la suma coincide", un código de estado o un fragmento del mensaje. Un campo que cambia de nombre o de tipo en `GET /runs` puede pasar sin que nada falle.
- **Está acoplada a la estructura actual** en unos 15 puntos: parchea `main.crud.<función>`, `main.MODELOS_DIR`, `main.joblog`, `crud.local_user_name` y `crud.random.sample`; importa `main._inicio_del_manifiesto` y seis funciones privadas de `crud`; y usa una sesión falsa (`SinFilas`) que depende de qué llamadas hace cada función por dentro. Las fases 1, 2 y 6 mueven exactamente eso.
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

1. El esquema OpenAPI guardado como archivo de referencia: detecta cualquier ruta, parámetro o código que cambie (fases 2 y 5).
2. Para cada endpoint de lectura, la respuesta completa guardada sobre datos fijos, con ids y fechas normalizados (fases 2, 3 y 6).
3. La lista de nombres públicos de `crud` con sus firmas (fase 1).

**0.8 — Caminos de error (fase 5).** Un test parametrizado por endpoint de escritura que fuerza la falla de su llamada a `crud` y fija el código, el detalle y que no quede nada escrito.

**0.9 — Alcance de un run (fase 4).** Para cada combinación de snapshot, fechas, idioma, confianza y foros: que `mensajes_para_run`, `mensajes_limpios_para_run`, el CSV exportado, el conteo y la cobertura den el mismo conjunto de `id_m`. Más el SQL generado por cada función, guardado como referencia.

**0.10 — Medición para la fase 6.** Un contador de consultas por pedido y un cronómetro, que registran sin afirmar nada. Se guarda la medición actual de `GET /runs`, `/model-instances`, `/evolucion/series`, `/runs/{id}/progress`, la cobertura y el preprocesamiento por lotes.

**0.11 — Rarezas fijadas.** Un test por cada rareza de la lista, marcado como "rareza conocida", que documenta el comportamiento actual.

**0.12 — Acoplamiento a la estructura.** No se toca ahora. Queda la lista de los 15 puntos y la regla para las fases 1 y 2: los nombres que los tests parchean o importan tienen que seguir existiendo en el mismo lugar. Donde eso no alcance (por ejemplo, `crud.local_user_name` parcheado para una función que después vive en otro módulo), el test se cambia en un commit previo y se demuestra verde contra el código viejo antes de mover nada.

**0.13 — Rutina de trabajo.** Corrida rápida (`-m "not lento"`, sin migraciones) después de cada paso; corrida completa de backend y frontend al cerrar cada fase; procedimiento para volver la base de prueba a cero.

**Terminado cuando**: la imagen construye; la suite completa pasa tres veces seguidas (una sobre base limpia) sin tocar código de producción; las 95 rutas tienen al menos un test; los archivos de referencia de 0.7 a 0.10 están guardados; y la lista de tests modificados y de `xfail` está validada.

---

## Fase 1 — Partir `crud.py` por dominio

`backend/lib/db_manager/crud.py` tiene 4.490 líneas y unas 190 funciones de 20 dominios.

**Pasos**

1. Convertirlo en un paquete `crud/` con un módulo por dominio: corpus, redes y foros, hilos, mensajes (lectura, estadísticas, escritura), versiones y alcance de run, resultados de modelo, configuración y snapshots, preprocesamiento y pipelines, schedules, usuarios, modelos e instancias, runs, evaluaciones, fichas, resúmenes.
2. `crud/__init__.py` re-exporta todos los nombres actuales, incluidas constantes y los privados que se usan desde afuera.
3. Sin tocar una sola línea de las funciones: solo se mueven.

**Verificación**: suite completa; listado de nombres de `crud` antes y después, idéntico.
**Riesgo**: bajo.

---

## Fase 2 — Partir `api/main.py` en routers

`backend/api/main.py` tiene 2.711 líneas y unos 95 endpoints.

**Pasos**

1. Un router por recurso: general, modelos, instancias, prompts, mensajes, scheduler, scraping, snapshots, preprocesamiento (hoy partido en dos bloques), runs, evaluaciones, runs importados, tópicos de un run, cluster (exportar e importar).
2. Mover los schemas Pydantic a un módulo de schemas y los serializadores (`_run_a_dict` y similares) a otro.
3. Un solo `get_db` compartido (hoy está duplicado en `evolucion.py`).
4. `main.py` queda con la creación de la app y el registro de routers. Se conserva el orden de registro de rutas.

**Verificación**: suite de API; comparación del esquema OpenAPI antes y después (mismas rutas, parámetros y respuestas).
**Riesgo**: bajo.

---

## Fase 3 — Estados y reglas compartidas en un solo lugar

**Pasos**

1. Módulo liviano (sin numpy) con las constantes de estado (`READY`, `RUNNING`, `FINISHED`, `ERROR`, `INTERRUPTED`), hoy escritas como texto en 17 archivos. Los valores no cambian.
2. Las claves de `params_r` (`fecha_inicio`, `fecha_fin`, `idiomas`, `prob_min`, `prob_max`, `foros`, `cluster`, `serie`) pasan a leerse con funciones de ese módulo.
3. La regla de `derivar_hilos`, hoy copiada en la API porque no puede importar `nlp_processor`, pasa a una función única que usan los dos lados.
4. La API deja de consultar modelos directo y pasa por `crud` (misma consulta, movida).
5. `topic_shared_threads` (cálculo con numpy) sale de `crud` a un módulo propio; `crud` mantiene un alias con el mismo nombre.

**Verificación**: suite completa.
**Riesgo**: bajo.

---

## Fase 4 — Un solo alcance de run

El alcance (snapshot, fechas, idioma, confianza, foros) está implementado tres veces: `mensajes_para_run`, `mensajes_limpios_para_run` y la combinación que arma la API para el CSV del cluster. La equivalencia hoy se mantiene a mano.

**Pasos**

1. Crear un objeto de alcance que se construye desde un run y sabe aplicarse a una consulta sobre `messages`.
2. Reemplazar las tres implementaciones por ese objeto, de a una, comparando en cada paso.
3. Las funciones públicas conservan nombre, firma y lo que devuelven.

**Verificación**: suite, más comparación del SQL generado y de las filas devueltas por cada función, antes y después, para todas las combinaciones de filtros del conjunto de prueba.
**Riesgo**: medio. Es el punto donde un error cambiaría qué mensajes entran a un run.

---

## Fase 5 — Errores y transacciones de la API

Hay 31 `except Exception` que devuelven 400 y 49 `rollback` escritos a mano.

**Pasos**

1. Relevar, endpoint por endpoint, qué excepción da qué código (tabla que queda en el PR).
2. Centralizar el patrón commit/rollback en un único ayudante, y la traducción de excepciones a códigos donde sea idéntica.
3. Los endpoints cuyo manejo es distinto del patrón se dejan como están.

**Verificación**: suite de API, con énfasis en los caminos de error.
**Riesgo**: medio. Si un caso no encaja exacto en el patrón, no se toca.

---

## Fase 6 — Eficiencia en el backend

Cada punto es un cambio independiente, con su comparación de resultados. Ordenados por impacto.

| # | Qué | Cambio |
|---|---|---|
| 6.1 | Preprocesamiento por lotes: cada lote repite la consulta desde el principio y vuelve a recorrer lo ya procesado (costo cuadrático) | Paginar por `id_m > último`; traer solo `id_m` y el texto |
| 6.2 | `GET /runs`: consultas extra por instancia y dos chequeos de disco por run; se pide cada 3 a 10 segundos | Precargar las relaciones que usa el serializador; un solo listado del directorio de modelos por pedido |
| 6.3 | `GET /model-instances`: carga todas las runs de cada instancia para saber cuál la entrenó | Traer solo la run de entrenamiento |
| 6.4 | `/evolucion/series`: trae todas las runs y filtra en Python | Filtrar en la consulta |
| 6.5 | `/runs/{id}/progress` y `/log`: releen el log entero en cada refresco | Caché por fecha de modificación y tamaño del archivo |
| 6.6 | Mensajes de un tópico al azar: `ORDER BY RAND()` con cuatro joins y texto | Elegir ids primero y traer el detalle después |
| 6.7 | Cobertura de preprocesamiento: dos conteos sobre el mismo alcance | Una sola consulta |
| 6.8 | Chequeos de existencia con `obtener_run` (cuatro joins) | Consulta por clave primaria |
| 6.9 | `/resumen`: cinco conteos sobre tablas de millones por llamada | Caché corta en la API |
| 6.10 | `/evolucion/analizar`: recalcula todo y lee cada run dos veces | Leer una vez; caché por runs y parámetros (las runs terminadas no cambian) |
| 6.11 | Import de CSV: el archivo entero en memoria tres veces | Lectura en flujo |

**Verificación**: suite; mismas filas antes y después; consultas y tiempos contra `backend/tests/referencias/linea_de_base_fase6.json`; tiempos medidos además sobre la base real (solo lectura) para 6.1, 6.2, 6.6 y 6.7.
**Lo que mostró la línea de base** (base de prueba, 235 runs y 191 instancias): `GET /runs` hace 15 consultas, 13 de ellas sobre `run` (el N+1 existe, pero sólo para las tareas de inferencia); `GET /model-instances` hace una sola consulta y tarda 90 ms, así que 6.3 no saca consultas sino filas; `/evolucion/series` hace una consulta; el preprocesamiento por lotes no muestra a esta escala que un lote tarde más que el anterior, y hay que medirlo con el corpus real antes de darlo por cierto.
**Notas**: 6.6 cambia qué muestra al azar sale, no su distribución. 6.9 y 6.10 introducen un atraso acotado en los datos mostrados; el tiempo de caché se acuerda antes de implementarlos.
**Riesgo**: bajo a medio según el punto.

---

## Fase 7 — Frontend: cliente único y capa de datos

**Pasos**

1. Un solo cliente HTTP en `components/api.py`; se eliminan los propios de `Mensajes.py` y `Pipelines.py` conservando sus tiempos de espera y mensajes de error.
2. Un módulo de cargadores compartidos para los catálogos (`/runs` se pide en 10 lugares, `/model-instances` en 8, `/snapshots`, `/models` y `/preprocessing/pipelines` en 6).
3. Caché de catálogos con invalidación al crear, editar o borrar.
4. En Tareas, los dos paneles que refrescan piden `/runs` una sola vez.
5. En Tópicos, reemplazar los hasta 20 pedidos seguidos por uno a `/evaluations`.
6. Quitar los `sys.path.insert` repetidos en 13 archivos.

**Verificación**: lista de chequeo manual por página; comparación de los pedidos a la API antes y después.
**Riesgo**: bajo a medio.

---

## Fase 8 — Orquestadores e infraestructura

**Pasos**

1. Extraer el esqueleto común de los dos orquestadores (ciclo, recuperación de corridas colgadas, cierre).
2. Compartir entre los `standalone` lo que tienen duplicado de lectura de CSV y configuración.
3. Un archivo de versiones compartidas para los 11 `requirements.txt`, que hoy se mantienen iguales a mano.
4. Fijar la versión de la imagen de MariaDB a la que está corriendo hoy.

**Verificación**: suite; una corrida de preprocesamiento y una de modelo de punta a punta sobre la base de prueba; reconstrucción de las imágenes.
**Riesgo**: bajo.

---

## Fase 9 — Opcional, al final

Son los dos puntos que menos se pueden verificar automáticamente. Se deciden cuando el resto esté cerrado.

- **Páginas grandes del frontend**: `Topicos.py` (2.046 líneas), `Modelos.py` (1.344), `Comparar.py` (1.292), `Evolucion.py` (1.100). Partir en un módulo por sección. Verificación manual.
- **Modelos de tópicos**: subir a la clase base lo repetido (log nulo definido cuatro veces, validación de ids, guardado y carga). Mover clases puede romper la carga de modelos ya entrenados, así que cada paso se prueba cargando un modelo guardado de cada tipo.

---

## Rarezas encontradas (se anotan, no se corrigen)

1. ~~**Sandbox de preprocesamiento**: la fecha de fin se comparaba como medianoche y dejaba afuera casi todo el último día.~~ Corregido por el merge de la suite de tests; ya no aplica.
2. **`POST /runs`**: el error "la instancia ya posee un entrenamiento" queda atrapado por el manejador genérico y sale con el detalle aplanado.
3. **Reintentar una run**: la documentación dice que solo acepta ERROR; el código también acepta INTERRUPTED. Como una tarea del cluster espera su resultado en INTERRUPTED, reintentarla la pasa a READY y el orquestador local la tomaría.
4. **Zip del modelo entrenado**: exige el manifiesto en la raíz, mientras que el import del resultado lo acepta dentro de una carpeta.
5. **`PATCH /preprocessing/modules`**: descarta los campos nulos, así que no se puede vaciar un campo; `PATCH /models` sí lo permite.
6. **Dashboard**: guarda en caché también los errores de la API, por 300 segundos.
7. **Errores sin rollback** en algunos caminos (borrar run, cambiar estado de red). Parece inofensivo.
8. **Documentación vieja**: `get_session` habla de Flask; `exportar_run_yaml` dice que `nlp_processor` todavía no existe.
9. **Validación de fechas duplicada** en la exportación de mensajes; uso de `payload.dict()`, obsoleto.

10. **BERTopic cargado de disco, con `numpy 1.26.4`**: al inferir con un modelo ya entrenado deja mensajes sin tópico (-1), cuando debería asignar cada uno a su tópico más cercano. Con numpy 2 no pasa. `numpy 1.26.4` es la versión del orquestador de procesamiento, así que afecta a las inferencias reales. Encontrado al correr la suite con esa versión (2026-11-16); fijado con `xfail` en `backend/tests/unit/test_modelos_pesados.py`. No se resuelve en este refactor.
11. **Orden de las estadísticas con empates**: `/mensajes/estadisticas/por-idioma` ordena por cantidad, y entre idiomas con la misma cantidad el orden cambia de una consulta a la otra (la consulta no tiene desempate). Encontrado al guardar las referencias (2026-11-16); los tests comparan con los empates en un orden fijo.
12. **Endpoints que no atrapan un error inesperado**: casi todos los de escritura contestan 400 si la base falla, pero `POST /runs-importados`, `DELETE /runs-importados/{id}`, `POST /runs/{id}/interrupt` y `POST /evolucion/analizar` no tienen ese manejo y contestarían 500. Además, un `LookupError` da 404 sólo en 6 endpoints (en el resto sale como 400) y un `ValueError` da 409 en 11 y 400 en los demás. Fijado en `backend/tests/api/test_caminos_de_error.py` (2026-11-16).

## Pendiente de decidir

- Cómo resolver el conflicto de numpy en la imagen de tests (paso 0.1).
- Autorizar el export del snapshot 2019 desde la base real (paso 0.2, solo lectura).
- Tiempos de caché de 6.9 y 6.10.
- Si la fase 9 entra o queda afuera.
