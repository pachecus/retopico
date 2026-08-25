# api

API pública vía FastAPI. Es lo único que el frontend consume — nadie más
expone puertos hacia afuera.

Importa `lib/db_manager` (y a futuro `lib/nlp_processor`) en su propio proceso:
no hay HTTP entre la API y la base. Por eso el build context del Dockerfile es
`backend/` y no esta carpeta, así la imagen puede copiar `lib/` adentro.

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

Para **crearlas** hace falta el entorno local — ver el
[README de db_manager](../lib/db_manager/README.md).

Además monta el volumen `logs` en **solo lectura**: los logs los escriben los
orquestadores y la API sólo los sirve al frontend. Es la única forma que tienen
de compartir archivos, siendo contenedores distintos.

## Endpoints

| Ruta | Devuelve |
|---|---|
| `GET /health` | Estado del servicio y de la conexión a la base. |
| `GET /resumen` | Totales por tabla. |
| `GET /social-media` | Catálogo de redes sociales. |
| `GET /preprocessing-pipelines` | Catálogo de pipelines. |
| `GET /models` | Catálogo de modelos de tópicos. |
| `GET`·`POST /scheduler/jobs` | Jobs del orquestador de scraping. |
| `GET`·`PATCH /scheduler/jobs/{id}` | Detalle y edición de un job. |
| `GET /scheduler/jobs/{id}/logs` | Corridas registradas de un job. |
| `GET /scheduler/jobs/{id}/logs/{nombre}` | Las líneas de una corrida. |
| `GET`·`POST /snapshots` | Cortes reproducibles del corpus. |
| `GET`·`POST /runs` | La cola del orquestador de procesamiento. |
| `GET /runs/{id_r}` | Detalle de una corrida. |
| `GET /runs/{id_r}/log` | Las líneas de su log. |

Dos criterios que conviene mantener al sumar endpoints:

- **Los catálogos devuelven id y nombre.** El frontend no muestra ids: un
  `id_pp: 1` no le dice nada a nadie. `/runs` devuelve las dos cosas — el id
  porque viaja en los payloads, el nombre porque es lo que se ve.
- **El cliente no elige el estado.** `POST /runs` no acepta `status_r`: una
  corrida nueva siempre nace en `READY`. Dejarlo elegir sería dejarlo encolar
  algo que el orquestador nunca va a levantar.

## Nada de esto es sincrónico

Encolar una corrida devuelve enseguida; el orquestador la levanta en su próximo
ciclo. La API no espera, no puede cancelar y no se entera de los errores en el
momento — para eso están `status_r` y los logs. Por lo mismo, `GET
/runs/{id}/log` devuelve 404 mientras la corrida está encolada: el archivo
recién existe cuando el orquestador la empieza.
