# Plan: Biterm Multisource Pipeline

## Context

Crear un nuevo experimento que agrega texto de 5 fuentes (YouTube, Forobolso, Reddit, X, GameOver) dentro de un rango de fechas configurable, y corre el modelo Biterm Topic Model sobre el corpus combinado. El usuario ya tiene scrapers individuales para cada fuente — el trabajo es unificarlos bajo una interfaz común.

---

## Estructura de archivos a crear

```
Biterm Multisource/
├── PLAN.md              ← este archivo
├── config.yaml          ← configuración del usuario (fechas, fuentes, modelo)
├── pipeline.py          ← punto de entrada, orquesta todo
├── preprocessor.py      ← preprocess() extraído de Biterm Experiment/biterm_experiment.py
└── adapters/
    ├── __init__.py
    ├── youtube_adapter.py
    ├── forobolso_adapter.py
    ├── reddit_adapter.py
    ├── twitter_adapter.py
    └── gameover_adapter.py
```

---

## config.yaml (schema)

```yaml
date_range:
  start: "2026-05-01"   # ISO 8601, inclusive
  end:   "2026-05-10"   # ISO 8601, inclusive

model:
  n_topics: 10
  random_state: 42
  min_corpus_size: 20   # aborta si hay menos docs tras preprocesar

output:
  dir: "output"
  save_corpus: true     # guarda el corpus crudo en output/corpus_<start>_<end>.txt

sources:
  youtube:
    enabled: true
    channels: [fedevigevani, elbananerooficial, GekkoH]
    max_comments_per_video: 500
    max_videos_per_channel: 5

  forobolso:
    enabled: true
    delay_seconds: 0.3

  reddit:
    enabled: true
    subreddit: "uruguay"
    listing: "new"          # "new" (recomendado, permite early-exit) o "hot"
    max_posts: 100

  twitter:
    enabled: true
    session_file: "../X/x_session.json"
    search_query: "uruguay"
    max_posts: 200

  gameover:
    enabled: true
    delay_seconds: 2.0
    forums: [76, 12]        # IDs de foros a scrapear; [] = todos (lento)
```

---

## Contrato de cada adapter

Todos exponen exactamente:
```python
def fetch(start_date: date, end_date: date, config: dict) -> list[str]
```
Retorna lista de strings crudos (sin preprocesar). Nunca levanta excepción — loguea y retorna `[]` si falla.

---

## Lógica por adapter

### youtube_adapter.py
- Reutiliza `get_latest_video()` y `get_comments()` de `YouTube/pipeline.py`
- Filtra videos cuyo `snippet.publishedAt` cae en `[start_date, end_date]`
- Paginación de `playlistItems.list` se detiene cuando `publishedAt < start_date`
- Captura `HttpError 403` (quota agotada o comments desactivados) → warning + continúa
- `load_dotenv()` se llama en `pipeline.py`, no en el adapter

### forobolso_adapter.py
- Adapta `get_topics_activos()` de `Forobolso/comentarios.py`:
  - Early-exit cambia de `date < target_date` → `date < start_date`
- Adapta `get_comentarios_del_dia()`:
  - Condición cambia de `ts.date() == target_date` → `start_date <= ts.date() <= end_date`
  - Stop de paginación: cuando toda la página está antes de `start_date`
- Retorna los campos `"mensaje"` de cada post

### reddit_adapter.py
- Llama `/r/{subreddit}/new.json?limit=100` paginando con cursor `after`
- Early-exit cuando `created_utc < start_date` (válido solo con `listing: "new"`)
- Para cada post en rango: agrega `selftext` si no vacío, luego fetchea comentarios del post
- Aplana el árbol de comentarios recursivamente (lógica de `Reddit/publicacion.py`)
- Filtra bodies `"[deleted]"` y `"[removed]"`
- `User-Agent: "script-tesis/1.0"`, `time.sleep(1)` entre fetches de comentarios

### twitter_adapter.py
- Verifica que `session_file` exista; si no → print warning y `return []`
- Construye URL: `https://x.com/search?q={query}+since:{start}+until:{end_plus_one}&f=live`
  - `until` = `end_date + timedelta(days=1)` (X lo trata como exclusivo)
- Importa y llama `scrape_feed` de `X/feed_scraper.py` con `asyncio.run()`
- Antes de llamar, parchea `feed_scraper.SESSION_FILE` con la ruta absoluta resuelta desde config
- Detecta login-wall en el retorno: si `posts == []` loguea instrucción de re-autenticar
- Filtra `post["timestamp"]` client-side para asegurarse que cae en el rango

### gameover_adapter.py
Reescribe los 3 scripts secuenciales como funciones internas:
```python
def _get_forum_ids(config) -> list[str]    # Si config["forums"] no vacío, los usa directo
def _get_thread_ids(forum_id, delay) -> list[str]    # Pagina f-NN hasta 404/vacío
def _get_thread_messages(thread_id, start_date, end_date, delay) -> list[str]
    # Paginación t-NN-p-N.html
    # Parsea posttop con regex: r"(\d{2}-\d{2}-\d{4})" → strptime("%d-%m-%Y")
    # Filtra por rango; si toda la página es anterior a start_date → break
def fetch(...) -> list[str]    # Orquesta los tres pasos
```
- Si fecha no parseable en posttop → log warning + skip post (no crash)

---

## Flujo de pipeline.py

```
1. load_dotenv()
2. sys.stdout.reconfigure(encoding='utf-8', errors='replace')
3. Cargar config.yaml con PyYAML
4. Parsear start_date, end_date como datetime.date
5. Para cada source habilitado → adapter.fetch(start_date, end_date, source_config)
   - Cada llamada en try/except; failure → warning, continúa
   - Log conteo por fuente
6. Combinar: all_docs = suma de todas las listas
7. Log total documentos crudos
8. clean_docs = [preprocess(d) for d in all_docs]
9. clean_docs = [d for d in clean_docs if d.strip()]
10. Si len(clean_docs) < min_corpus_size → sys.exit con mensaje claro
11. Si output.save_corpus → escribir output/corpus_<start>_<end>.txt
12. Entrenar modelo:
    X, vocab = btm.get_words_freqs(clean_docs)
    biterms   = btm.get_biterms(X)
    model     = btm.BTM(...)
    model.fit_transform(X, biterms)
13. Imprimir topics a stdout
14. Guardar output/topics_<start>_<end>.txt
```

---

## Archivos críticos de referencia

| Archivo | Qué reusar |
|---|---|
| `Biterm Experiment/biterm_experiment.py` | `preprocess()` completa, patrón `BTM.fit_transform()` |
| `Forobolso/comentarios.py` | `get_topics_activos()`, `get_comentarios_del_dia()`, `limpiar_html()`, headers, UY_TZ |
| `YouTube/pipeline.py` | `get_latest_video()`, `get_comments()` |
| `Reddit/publicacion.py` | lógica de aplanado recursivo del árbol de comentarios |
| `X/feed_scraper.py` | `scrape_feed()` async (importar directamente) |
| `GameOver Uruguay/3_messages_in_foro.py` | lógica de paginación y parseo de `posttop`/`posttext` |

---

## requirements.txt — cambios

Agregar solo:
```
pyyaml
```
Todo lo demás ya está (`requests`, `beautifulsoup4`, `playwright`, `google-api-python-client`, `youtube-transcript-api`, `bitermplus`, `nltk`, `python-dotenv`).

---

## Verificación

```bash
cd "Biterm Multisource"

# Smoke test con rango corto y solo Forobolso + Reddit (sin API keys ni sesión)
# Editar config.yaml: youtube.enabled=false, twitter.enabled=false, gameover.enabled=false
python pipeline.py

# Test completo (requiere YT_API_KEY en .env y x_session.json)
python pipeline.py
```
Verificar:
- Log por fuente con conteo de documentos
- Archivo `output/corpus_*.txt` generado
- Topics impresos en consola y guardados en `output/topics_*.txt`
- Si falta `x_session.json` → mensaje claro, no crash
