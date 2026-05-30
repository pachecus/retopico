markdown_content = """# X (Twitter) Scraper Suite

Este proyecto es un conjunto de herramientas en Python diseñado para extraer información de **X (Twitter)** de forma automatizada. El sistema utiliza un mecanismo de persistencia de sesión mediante la extracción de cookies para evitar bloqueos, saltear muros de login y permitir el scraping de feeds, búsquedas o comentarios de manera fluida.

---

## 🚀 Cómo funciona (Flujo de trabajo)

Para evitar que X bloquee el acceso o solicite login constantemente, el proyecto divide el proceso en dos etapas:

1. **`guardar_sesion.py`**: Abre un navegador real (Chrome o Edge) controlado por automatización. Inicias sesión manualmente una única vez, y el script extrae las cookies de tu navegador guardándolas en un archivo local llamado `x_session.json` en formato compatible con Playwright.
2. **Scrapers (`feed_scraper.py` y `post_scraper.py`)**: Ambos scripts cargan automáticamente el archivo `x_session.json` al iniciarse. Esto les permite navegar por X simulando que ya estás logueado en tu cuenta, evitando pantallas de inicio de sesión y bloqueos rápidos.

---

## 🛠️ Requisitos e Instalación

### 1. Archivos del Proyecto

Asegúrate de tener los siguientes scripts en el mismo directorio de trabajo:

- `guardar_sesion.py` — Gestor de credenciales y cookies de sesión.
- `feed_scraper.py` — Extractor de tweets desde búsquedas o perfiles.
- `post_scraper.py` — Extractor de un tweet específico y sus respuestas/comentarios.

### 2. Dependencias de Python

Este proyecto requiere Python 3.8 o superior. Instala las librerías necesarias ejecutando:

```bash
pip install DrissionPage playwright
playwright install chromium
```
