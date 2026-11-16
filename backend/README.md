# backend

[← Volver al índice](../README.md#mapa-de-la-documentación)

Todo lo que corre del lado del servidor: una API, los orquestadores que hacen el
trabajo pesado y las librerías que comparten. El frontend vive aparte, en
[`frontend/`](../frontend/README.md), y sólo habla con la API.

| Carpeta | Qué es |
|---|---|
| [`api/`](api/README.md) | La API pública, en FastAPI. Es lo único que consume el frontend y el único puerto del backend hacia afuera. |
| [`lib/`](lib/README.md) | Las librerías compartidas. Se importan; no son contenedores ni tienen puerto. |
| [`orchestrators/`](orchestrators/README.md) | Los procesos que ejecutan: dos servicios que corren siempre (recolección y procesamiento) y los ejecutores para el cluster. |

## Cómo se relacionan

La API y los dos orquestadores son tres contenedores distintos, y cada uno
importa de `lib/` lo que necesita en su propio proceso. No se llaman entre sí:
se coordinan por la base. La API escribe lo que el usuario pide —un horario, una
tarea encolada— y cada orquestador lo lee en su próximo ciclo.

**Nadie toca MariaDB salvo [`lib/db_manager`](lib/db_manager/README.md).** Todo
acceso a la base, de la API o de un orquestador, pasa por ahí.

El build context de las tres imágenes es esta carpeta, y no la de cada servicio,
porque todas necesitan copiar `lib/` adentro. En desarrollo el código va además
montado como volumen, así que un cambio en `lib/` se toma reiniciando el
servicio, sin rebuildear.
