# MvdeoPortal — Scraper de comentarios

Scraper de comentarios de usuarios publicados en [montevideo.com.uy](https://www.montevideo.com.uy). Genera un CSV con columnas `text`, `date` y `article_url`.

Los comentarios se renderizan con JavaScript, por lo que el scraper usa **Playwright** (Chromium headless) para obtenerlos. El descubrimiento de artículos se hace con requests + BeautifulSoup, sin JS.

---

## Requisitos

```bash
pip install playwright requests beautifulsoup4
playwright install chromium
```

---

## Uso

Desde la raíz del repositorio:

```bash
# Scraping normal — descubre artículos y extrae comentarios en el rango de fechas
python MvdeoPortal/scraper.py --start 2025-01-01 --end 2026-05-30

# Con ruta de salida personalizada
python MvdeoPortal/scraper.py --start 2025-01-01 --end 2026-05-30 --output data/comentarios.csv

# Modo debug — inspecciona una URL y muestra el DOM renderizado, sin escribir CSV
python MvdeoPortal/scraper.py --start 2025-01-01 --end 2026-05-30 --debug-url https://www.montevideo.com.uy/Noticias/...-uc963673
```

### Argumentos

| Argumento | Requerido | Default | Descripción |
|---|---|---|---|
| `--start` | Sí | — | Fecha de inicio `YYYY-MM-DD` |
| `--end` | Sí | — | Fecha de fin `YYYY-MM-DD` |
| `--delay` | No | `1.5` | Segundos de espera entre artículos |
| `--output` | No | `MvdeoPortal/comentarios_INICIO_FIN.csv` | Ruta del CSV de salida |
| `--debug-url` | No | — | Inspecciona una URL y sale (no genera CSV) |

---

## Cómo funciona

### 1. Descubrimiento de artículos (`get_article_urls`)

Se recorren la homepage y las siguientes secciones (hasta 3 páginas cada una):

- Noticias
- Fútbol.uy
- Pantallazo
- Negocios & Tendencias
- Ciencia y tecnología
- Tiempo libre
- Modo saludable
- Columnistas

De cada página HTML se extraen los `<a href>` que terminan en `-ucNNNNNN` (patrón identificador de artículo de montevideo.com.uy). Se deduplicán por ID de artículo.

### 2. Extracción de comentarios (`_scrape_comments_batch`)

Para cada artículo descubierto:

1. Playwright navega a la URL y espera a que aparezca `div.comment`.
2. Lee el número total de páginas de comentarios desde `#com_cant_pag2`.
3. Para cada página llama a `MVD.CMS.ComPag.pag(N)` (función JS del sitio) para avanzar la paginación y espera a que se renderice.
4. Parsea el HTML con BeautifulSoup: extrae `span.fechahora` y `div.commentText` de cada comentario.
5. Filtra por rango de fechas (`--start` / `--end`).

### 3. Salida

El CSV resultante tiene tres columnas:

| Columna | Descripción |
|---|---|
| `text` | Texto del comentario (espacios normalizados) |
| `date` | Fecha en formato `YYYY-MM-DD` |
| `article_url` | URL del artículo de origen |

---

## Modo debug

Útil para verificar que el scraper detecta comentarios en un artículo específico antes de correr el scraping completo. Imprime:

- Total de comentarios según el contador del sitio
- Número de páginas de comentarios
- Los primeros 3 comentarios extraídos del DOM
