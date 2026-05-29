# Scraper ForoBolso

Extrae todos los comentarios de un día específico de [ForoBolso](https://forobolso.uy/foro/), el foro de hinchas del Club Nacional de Futbol.

## Cómo funciona

ForoBolso usa **NodeBB**, un software de foro que expone una API REST pública sin necesidad de autenticación. El scraper usa esa API directamente, sin parsear HTML.

El flujo es el siguiente:

1. Consulta `/api/recent` para obtener los hilos con actividad en la fecha objetivo.
2. Para cada hilo activo, calcula cuántas páginas de posts tiene y arranca desde la **última página hacia atrás**, evitando recorrer todo el historial.
3. Detiene la paginación en cuanto encuentra una página sin posts de la fecha objetivo.
4. Limpia el contenido de cada post: elimina etiquetas HTML, decodifica entidades y remueve menciones `@usuario`.

Todas las fechas y horas se manejan en **hora Uruguay (UTC-3)**.

## Datos que extrae

Por cada comentario:

| Campo | Descripción |
|---|---|
| `foro` | Título del hilo donde fue publicado el comentario |
| `fecha` | Fecha y hora en formato `DD/MM/YYYY HH:MM` (hora Uruguay) |
| `mensaje` | Texto del comentario, limpio de HTML y menciones de usuarios |

No se recopila ningún dato de usuarios.

## Uso

```bash
python comentarios.py
```

Por defecto extrae los comentarios del día actual. Para cambiar la fecha, modificar la línea:

```python
target = hoy_uy()
```

Por ejemplo, para el 13 de mayo de 2026:

```python
target = date(2026, 5, 13)
```

## Salida

El script imprime un resumen en consola y guarda un archivo CSV en el mismo directorio:

```
forobolso_YYYY-MM-DD.csv
```

Ejemplo de salida en consola:

```
--- Comentarios de ForoBolso del 13/05/2026 ---

Topics con comentarios: 2

============================================================
[13/05/2026 11:11] [Periodistas Farandula- Chusmerios Deslices]
Que hace Fantino laburando acá?
----------------------------------------
[13/05/2026 22:00] [Periodistas Farandula- Chusmerios Deslices]
Ya la echaron de una radio por cuestionar a Ruglio.
----------------------------------------
```

## Dependencias

Solo usa librerías del proyecto, sin instalar nada adicional:

- `requests` — llamadas HTTP a la API de NodeBB
- `pandas` — exportar a CSV
- `re`, `html`, `time`, `datetime` — stdlib de Python
