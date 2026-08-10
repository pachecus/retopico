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

## Endpoints

Por ahora solo lo mínimo. Las estadísticas se suman cuando el frontend las
necesite.

| Ruta | Devuelve |
|---|---|
| `GET /health` | Estado del servicio y de la conexión a la base. |
| `GET /resumen` | Totales por tabla. |
