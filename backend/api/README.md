# api

[← Volver al índice](../../README.md#mapa-de-la-documentación)

API pública vía FastAPI. Es lo único que el frontend consume — nadie más
expone puertos hacia afuera.

Importa [`lib/db_manager`](../lib/db_manager/README.md), [`lib/joblog`](../lib/joblog/README.md) (para leer los logs que sirve) y
[`lib/resultado_modelo`](../lib/resultado_modelo/README.md) (para leer los resultados que vuelven del cluster) en su
propio proceso: no hay HTTP entre la API y la base. No
importa [`lib/nlp_processor`](../lib/nlp_processor/README.md): su imagen no tiene numpy ni torch, y no los necesita. Por eso el build context del Dockerfile es
`backend/` y no esta carpeta, así la imagen puede copiar `lib/` adentro.

## Cómo está organizado el código

`main.py` crea la app y registra los routers; no tiene endpoints. Se sigue
arrancando con `uvicorn main:app`.

| Archivo | Qué tiene |
|---|---|
| `main.py` | La app, el chequeo de la base al arrancar y el registro de los routers. |
| `routers/general.py` | `/health`, `/resumen` y `/social-media`. |
| `routers/modelos.py`, `routers/instancias.py`, `routers/prompts.py` | El catálogo de modelos, sus instancias y los prompts del modelo LLM. |
| `routers/mensajes.py` | `/mensajes/*`: conteo, muestreo, exportación y estadísticas. |
| `routers/scheduler.py`, `routers/collection.py` | Los jobs de recolección con sus logs, y la ventana del corpus con sus foros. |
| `routers/snapshots.py` | `/snapshots`. |
| `routers/preprocesamiento.py` | `/preprocessing/*`: módulos, pipelines, cobertura y sandbox. |
| `routers/runs.py` | La cola de tareas, su cobertura, su log y su progreso. |
| `routers/evaluaciones.py` | El catálogo de métodos y la cola de evaluaciones. |
| `routers/runs_importados.py` | La ficha de un run y los runs importados de otra base. |
| `routers/topicos.py` | `/runs/{id}/topicos/*`. |
| `routers/cluster.py` | Exportar una tarea al cluster (CSV, YAML, textos) e importar su resultado. |
| `evolucion.py` | `/evolucion/*` (ver abajo). |
| `schemas.py` | Los schemas Pydantic de los cuerpos de entrada. |
| `serializadores.py` | Cómo se arma la respuesta de un run, y `MODELOS_DIR`. |
| `validaciones.py` | Validaciones que comparten varios recursos. |
| `alcance.py` | La cobertura de un run y el CSV que exporta sus mensajes. Qué mensajes le tocan lo dice `crud.AlcanceDeRun`. |
| `dependencias.py` | `get_db`, la sesión que cada endpoint pide por `Depends`. |
| `errores.py` | `errores_http`: deshace la transacción y traduce la excepción a un código HTTP. |

Los routers no se importan entre sí: lo que comparten está en los seis módulos
de abajo de la tabla. Ninguno tiene prefijo ni etiquetas, así que cada ruta se
lee entera en su decorador.

| | |
|---|---|
| Puerto | 8404 |
| Salud | `GET /health` |

`/health` no es solo informativo: el healthcheck del contenedor lo consulta, y
el frontend espera a que dé `ok` antes de arrancar (`depends_on: condition:
service_healthy`). Devuelve `degraded` si la API está viva pero la base no
responde, y eso alcanza para marcar el contenedor como *unhealthy*.

La imagen trae `alembic`, así que las migraciones se pueden **aplicar** desde
acá:

```bash
docker exec api sh -c 'cd /app/lib/db_manager && alembic upgrade head'
```

También se pueden **crear** desde acá: `lib/` va montado, así que el archivo
nuevo queda en tu carpeta. Ver el
[README de db_manager](../lib/db_manager/README.md).

Además monta el volumen `logs` en **solo lectura**: los logs los escriben los
orquestadores y la API sólo los sirve al frontend. Es la única forma que tienen
de compartir archivos, siendo contenedores distintos.

También monta `orchestrators/processing/modelos` en `/modelos` (`MODELOS_DIR`):
es por donde salen y entran los modelos entrenados que van al cluster o vuelven
de él.

Y lee `USUARIO` del `.env`: con ese nombre queda cada run que se encola, y es el
autor de las fichas que se exportan. Es opcional; sin él los runs quedan sin
autor.

## Endpoints

No se listan acá: FastAPI los documenta solo, con el esquema de cada payload y un
formulario para probarlos desde el navegador.

| | |
|---|---|
| Swagger | <http://localhost:8404/docs> |
| ReDoc | <http://localhost:8404/redoc> |
| OpenAPI | <http://localhost:8404/openapi.json> |

Tener la lista también en este archivo sería mantener dos fuentes que se
contradicen: la tabla se desactualiza en el primer endpoint que alguien agregue
sin acordarse de tocarla.

Lo que sí vive acá es lo que redoc no puede contar — la **forma** de la API la
genera FastAPI, el **porqué** no. Dos criterios que conviene mantener al sumar endpoints:

- **Los catálogos devuelven id y nombre.** El frontend no muestra ids: un
  `id_pp: 1` no le dice nada a nadie. `/runs` devuelve las dos cosas — el id
  porque viaja en los payloads, el nombre porque es lo que se ve.
- **El cliente no elige el estado.** `POST /runs` y `POST /scheduler/jobs` no
  aceptan estado: se nace en `READY`. Y `PATCH /scheduler/jobs/{id}` sólo admite
  `READY`, que es rearmar un job. Los otros cuatro estados son resultados de una
  ejecución y los escribe el orquestador; un cliente poniéndolos no informa nada,
  miente sobre algo que no pasó.
- **Un borrado puede rebotar por el estado, no por el payload.** `DELETE
  /scheduler/jobs/{id}` devuelve 409 si el job está en `RUNNING` —es el lock de
  la corrida en curso, y sin la fila el cierre sería un UPDATE de cero filas que
  no lanza— o en `ERROR`, que es lo que mantiene detenido al orquestador hasta
  que alguien revise: borrarlo levantaría la parada salteando justamente la
  revisión que la motiva.
- **Retirar una red no la esconde de los datos.** `/social-media` devuelve las
  retiradas con `enabled_sm` en False y no las filtra: esa misma lista arma los
  filtros de Mensajes y Pipelines, y los mensajes de una red retirada siguen
  siendo corpus. Filtrarlas en el endpoint sería esconder datos en la pantalla
  que existe para explorarlos. Cada consumidor decide: el combo de crear un
  schedule sí se queda con las activas, porque un job de una red retirada no lo
  levanta nadie.
- **Los logs sobreviven al schedule.** Son archivos en el volumen, que la API
  monta en sólo lectura, así que un borrado no los toca.
  `/scheduler/logs/huerfanos` es el camino a los de un job que ya no está — los
  otros dos endpoints de logs cuelgan de `/scheduler/jobs/{id}/`, que deja de
  existir en la pantalla.
- **Un resultado del cluster se importa una sola vez y solo en su corrida.**
  `POST /runs/{id}/importar/modelo` rebota con 409 si el `.zip` es de otro modelo,
  de otro tipo (entrenamiento o inferencia), trae otro `id_r` en el manifiesto, o
  la corrida ya tiene tópicos: importar encima mezclaría dos resultados sin que
  nada lo avise. Y con 400 si algún `id_m` no existe en esta base (un resultado
  hecho sobre otra copia del corpus), antes de escribir nada. Guarda con
  `crud.guardar_resultado_modelo`, la misma función que usa el orquestador local.
- **El CSV procesado tiene que ser de la corrida.** No trae manifiesto, y sus
  textos se guardan como versiones del pipeline de la corrida elegida: uno ajeno
  dejaría textos de otro pipeline sin ningún aviso. `POST /runs/{id}/importar`
  rebota con 409, antes de escribir nada, si el archivo se llama
  `run_<ID>_...` con otro `<ID>`, o si algún `id_m` queda fuera del alcance de la
  corrida (fechas, snapshot, idioma y foros, lo mismo que exporta `/exportar/csv`). El
  nombre ataja dos corridas con el mismo rango y distinto pipeline, que el
  alcance no distingue; un archivo renombrado solo pasa por el segundo chequeo.
- **Las fuentes de una corrida se validan al crearla.** `params_r.foros` es la
  lista de `id_f` que entran; sin la clave, todos. `POST /runs` rebota con 400 si
  la lista viene vacía —sería una corrida sin mensajes— o si algún `id_f` no
  existe: arrancaría con menos fuentes de las elegidas sin que nada lo avise.
  `GET /mensajes/conteo` acepta el mismo filtro (`?foros=3&foros=4`) para que el
  número que se ve al encolar sea el de la corrida. El árbol de redes y foros
  para elegirlas sale de `GET /collection/foros`.
- **Una corrida del cluster espera en `INTERRUPTED`.** `POST /runs` con
  `for_cluster` la crea así (con `params_r.cluster = true`), el orquestador local
  no la toma, y lo que la cierra en `FINISHED` es importar su resultado. El
  importador de modelos solo acepta corridas marcadas y en ese estado. Por eso
  `POST /runs/{id}/importar` (el CSV del preprocesamiento) solo cierra corridas
  sin modelo: en una con modelo guarda los textos y deja el estado como está,
  así el import del modelo la sigue encontrando en `INTERRUPTED`. El CSV va
  primero: `/importar/modelo` rebota con 409 si a la corrida le falta
  preprocesamiento, porque cerrada ya no se ofrece el import del CSV.
- **Al cluster no se mandan textos a medio preprocesar.** `GET
  /runs/{id}/exportar/textos` rebota con 409 si a la corrida le faltan mensajes
  por preprocesar: el modelo correría en silencio sobre una parte. Ahí van los
  mensajes crudos (`/exportar/csv`) y el cluster preprocesa antes del modelo. `GET
  /runs/{id}/cobertura` dice de antemano cuál de los dos caminos toca.
- **El mapa de tópicos pide todo, sin recortar.** `GET /runs/{id}/topicos/relaciones`
  devuelve los tópicos del run con sus pesos (de ahí el frontend calcula la similitud
  de todos los pares), en cuántos hilos aparece cada uno y cuántos hilos comparte cada
  par, todos los que comparten al menos uno. `GET /runs/{id}/topicos/{id_dt}/mensajes`
  devuelve sus mensajes crudos con el texto preprocesado que vio el modelo: los más
  típicos (`orden=probabilidad`), una muestra al azar o los más recientes, los `n` que
  se pidan (sin tope práctico: el frontend tiene "Ver todos");
  `total` es lo que tiene el tópico, no lo devuelto. Con `desde` y `hasta` (días, los
  dos incluidos) trae sólo los de ese rango y `total` cuenta los del rango: es lo que
  usa «En el tiempo» para ver un tópico en un día, una semana o un mes. `desde`
  posterior a `hasta` da 422. Un tópico de otro run da 404.
- **Los tópicos por día vienen por día, siempre.** `GET /runs/{id}/topicos/por-dia`
  devuelve los tópicos del run con sus palabras y una fila por (tópico, día) con al
  menos un mensaje, para la pestaña «En el tiempo» de Tópicos. Juntar por semana o por
  mes lo hace el frontend: un run de varios años son unos miles de filas por tópico.
- **`/evolucion/*` tiene su propio archivo.** Vive en `evolucion.py` y
  `main.py` solo lo incluye, igual que a los routers de `routers/`. Una *serie* es un mismo modelo entrenado sobre ventanas de
  `largo` días que avanzan de a `largo - superposicion`:
  - `POST /evolucion/series/vista-previa` devuelve las ventanas y los mensajes de cada
    una, sin escribir nada.
  - `POST /evolucion/series` crea una instancia y una tarea de entrenamiento por ventana
    (una instancia se entrena una sola vez), locales o para el cluster. Cada tarea lleva
    `params_r.serie` con el nombre, el número de ventana y la configuración: es lo que
    identifica a la serie, y el orquestador no lo mira, así que no hay tabla ni
    migración. Es idempotente: con `solo_primera` se prueba la primera ventana y después
    la misma llamada sin esa opción crea el resto. Un nombre ya usado con otra
    configuración da 409.
  - `GET /evolucion/series` lista las series con el estado de sus tareas.
  - `POST /evolucion/analizar` calcula en el momento, con `lib/topic_evolution` y en solo
    lectura, cómo se vinculan los tópicos de los runs, y si las ventanas se superponen,
    también la comparación con la misma serie sin superposición. `modo_corrientes` elige
    qué vínculos arman las corrientes (`conectadas`, todos, o `mutuas`, los mejores pares
    mutuos), y `comparacion_modos` trae los números de las dos formas.

  `lib/topic_evolution` necesita numpy (fuera de esto, solo lo usa `GET
  /runs/{id}/topicos/relaciones`). Se importa recién al llamar a un endpoint: si la
  imagen no lo tiene, la API arranca igual y el endpoint de evolución contesta 503
  diciendo qué falta (`/topicos/relaciones`, en cambio, da 500).
- **Los prompts del modelo LLM son archivos, no filas, y no se editan.** `/prompts`
  lee y escribe los YAML de `lib/prompts_llm/catalogo` (fuera de git, ver su
  README). No hay `PUT`: "modificar" uno es `POST` con `basado_en`, y un nombre
  repetido rebota con 409 en vez de pisar el archivo, así un run siempre se puede
  rastrear al texto con el que corrió. Un prompt inválido rebota con 422 y la
  lista de **todos** los motivos, no solo el primero. `DELETE` rebota con 409 si
  alguna instancia lo usa (una instancia que apunta a un prompt borrado no se puede
  volver a entrenar), y crear o editar una instancia con un `prompt` que no está
  en el catálogo rebota con 400. Al exportar una corrida para el cluster,
  `/exportar/yaml` reemplaza el id por el prompt completo, porque el cluster no
  tiene el catálogo.

## Nada de esto es sincrónico

Encolar una corrida devuelve enseguida; el orquestador la levanta en su próximo
ciclo. La API no espera, no puede cancelar y no se entera de los errores en el
momento — para eso están `status_r` y los logs. Por lo mismo, `GET
/runs/{id}/log` devuelve 404 mientras la corrida está encolada: el archivo
recién existe cuando el orquestador la empieza.
