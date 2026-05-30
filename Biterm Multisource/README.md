# Biterm Multisource

Pipeline de topic modeling que agrega texto de múltiples fuentes sociales uruguayas y aplica el **Biterm Topic Model (BTM)** para descubrir tópicos latentes en el corpus combinado.

---

## Estructura

```
Biterm Multisource/
├── pipeline.py          # Entry point — orquesta ETL y entrenamiento
├── preprocessor.py      # Normalización de texto en español
├── config.yaml          # Configuración de fuentes, fechas y modelo
└── adapters/
    ├── reddit_adapter.py
    ├── forobolso_adapter.py
    ├── youtube_adapter.py
    ├── twitter_adapter.py
    ├── gameover_adapter.py
    └── militaria_adapter.py
```

---

## Fuentes integradas

| Adapter | Fuente | Método |
|---|---|---|
| `reddit_adapter` | Subreddits uruguayos (r/uruguay, r/CharruaDevs, etc.) | JSON API pública |
| `forobolso_adapter` | Foro de fútbol uruguayo | API REST + paginación |
| `youtube_adapter` | Canales uruguayos configurables | YouTube Data API v3 |
| `twitter_adapter` | X/Twitter en español | Playwright (browser automation) |
| `gameover_adapter` | Foro GameOver Uruguay | HTML scraping (BeautifulSoup) |
| `militaria_adapter` | Foro Uruguay Militaria (archivo histórico) | HTML scraping (BeautifulSoup) |

Todos los adapters implementan la misma interfaz:

```python
def fetch(start_date: date, end_date: date, config: dict) -> list[str]:
    ...
```

Si un adapter falla, el pipeline continúa con las fuentes restantes.

---

## Configuración

Todo el comportamiento se controla desde `config.yaml`:

```yaml
date_range:
  start: "2026-05-01"
  end:   "2026-05-10"

model:
  n_topics: 15
  random_state: 42
  min_corpus_size: 20   # aborta si el corpus final tiene menos documentos
  min_doc_tokens: 3     # descarta documentos con menos tokens tras preprocesado

sources:
  reddit:
    enabled: true
    subreddits: [uruguay, CharruaDevs, ...]
    listing: "new"      # "new" habilita early-exit por fecha
    max_posts: 50

  forobolso:
    enabled: true
    delay_seconds: 1.2

  youtube:
    enabled: false      # requiere YT_API_KEY en .env
    channels: [fedevigevani, ...]
    max_videos_per_channel: 2
    max_comments_per_video: 100

  twitter:
    enabled: true       # requiere x_session.json
    session_file: "../X/x_session.json"
    search_query: "uruguay"
    max_posts: 200

  gameover:
    enabled: true
    delay_seconds: 0.5
    max_forum_pages: 2
    forums: []          # [] = todos; o [76, 12] para foros específicos

  militaria:
    enabled: true
    delay_seconds: 2.0
    max_forum_pages: 3
    max_threads: 200
    forums: []          # [] = todos; o [29] para un foro específico
```

---

## Preprocesado

`preprocessor.py` aplica sobre cada documento:

1. Lowercase
2. Eliminación de URLs, @menciones, #hashtags
3. Eliminación de puntuación y dígitos
4. Tokenización
5. Filtrado de tokens:
   - Longitud ≤ 2 caracteres
   - Stopwords en español (NLTK)
   - Stopwords custom: expresiones de redes (`rt`, `lol`, `xd`, `dale`...), patrones de risa (`jaja`, `haha`...), variantes de `uruguay`, caracteres repetidos (`aaa`, `jjj`...)
6. Retorna tokens unidos por espacio

---

## Credenciales necesarias

| Fuente | Credencial |
|---|---|
| YouTube | Variable de entorno `YT_API_KEY` en archivo `.env` |
| Twitter | Archivo `x_session.json` con sesión de Playwright |

Las demás fuentes no requieren autenticación.

---

## Cómo ejecutar

```bash
cd "Biterm Multisource"
python pipeline.py
```

La salida muestra documentos recolectados por fuente, el corpus tras preprocesado y los tópicos descubiertos. El resultado también se guarda en `output/topics_<start>_<end>.txt`.

---

## Notas de diseño

- **Early-exit por fecha**: Reddit (listing=new), Forobolso, YouTube y GameOver detienen la paginación al encontrar contenido anterior a `start_date`, evitando requests innecesarios. Militaria no aplica early-exit porque el archivo no garantiza orden cronológico.
- **Rate limiting**: cada adapter respeta `delay_seconds` entre requests para no sobrecargar los servidores.
- **Uruguay Militaria es un archivo histórico**: el foro no tiene actividad reciente, por lo que devuelve 0 documentos para rangos de fechas del presente. Esto es comportamiento esperado.
