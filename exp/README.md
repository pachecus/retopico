# Detección de idioma

Dos piezas que hacen lo mismo (detectar idioma con `py3langid`) en dos contextos distintos:

| Archivo | Cuándo se usa | Qué hace |
|---|---|---|
| `lang_detect.py` | En el pipeline de scraping, mensaje por mensaje, a medida que van llegando | Paso (`step`) que **anota** `params` con el idioma detectado, sin tocar el texto |
| `detectLanguage.py` | Contra la base ya existente, corrida manual / cron | Recorre `messages`, detecta idioma y **escribe** `language_m` / `language_probability_m` |

Ambos usan **únicamente `py3langid`** (ya no hay fallback a `langdetect`). Se sacó `langdetect` porque:

- Duplicaba lógica sin aportar cobertura real (en la práctica casi nunca se llegaba a usar el fallback).
- Es no-determinístico por diseño (usa muestreo interno; se le fijaba una semilla para paliarlo, pero seguía siendo otro comportamiento a mantener).
- `py3langid` ya es el motor principal, es más rápido (no necesita red ni proceso externo), y permite restringir el set de idiomas candidatos, algo que `langdetect` no ofrece tan bien.

Menos código, un solo comportamiento que entender y testear.

---

## Idiomas relevantes para nuestros datos

Códigos ISO 639-1 que vamos a ver con más frecuencia:

- **`es`** — Español. El grueso de los mensajes.
- **`ca`** — Catalán.
- **`gl`** — Gallego.
- **`zxx`** — "No linguistic content" (código ISO 639-2, no es un idioma). Útil para mensajes que son solo emojis, URLs, números o texto sin contenido lingüístico real.
- **`pt`** — Portugués. Candidato a sumar porque el modelo puede confundirlo con gallego (son lingüísticamente muy cercanos) o con catalán en textos cortos.
- **`en`** — Inglés. Candidato a sumar por code-switching (mensajes que mezclan español/catalán/gallego con palabras o frases en inglés).

### Sobre `zxx`

Importante: **`py3langid` no tiene `zxx` como clase posible** — el modelo solo sabe clasificar entre idiomas reales, así que si le das un mensaje que es puro emoji o una URL, igual te va a devolver *algún* idioma con una probabilidad (normalmente baja). `zxx` no sale del clasificador, sale de una regla previa que vos apliques, por ejemplo:

```python
import re

def is_non_linguistic(text: str) -> bool:
    """Heurística simple: no queda nada alfabético después de sacar
    URLs, menciones, hashtags, emojis y puntuación."""
    stripped = re.sub(r"https?://\S+|@\w+|#\w+", "", text)
    stripped = re.sub(r"[^\w\s]", "", stripped, flags=re.UNICODE)
    return not re.search(r"[A-Za-zÀ-ÿ]", stripped)
```

Si `is_non_linguistic(message_m)` da `True`, asignás `zxx` directamente y ni llamás al clasificador. Esto no está implementado todavía en ninguno de los dos scripts — es una mejora a sumar si les interesa distinguir "sin idioma detectable" de "mensaje sin contenido lingüístico".

---

## Uso como paso del scraping (`lang_detect.py`)

Es un paso de pipeline con la firma estándar `(text, params) -> text`, registrado con el decorador `@step("lang_detect")`. No modifica el texto, solo completa `params`:

```python
from pipeline.steps import lang_detect  # ajustar el import según su estructura real

params = {}
texto_original = lang_detect.execute(raw_message, params)

print(params["language"])          # 'es'
print(params["probability"])       # 0.87
print(params["is_reliable"])       # True (>= 0.5)
print(params["top_languages"])     # [('es', 0.87)]
print(params["language_engine"])   # 'py3langid' o None
```

Para pedir más de un candidato (por ejemplo, para loguear ambigüedad en mensajes con code-switching):

```python
params = {"num_langs": 3}
lang_detect.execute(raw_message, params)
print(params["top_languages"])  # [('es', 0.55), ('ca', 0.30), ('en', 0.10)]
```

En un pipeline con varios pasos encadenados, simplemente se agrega `lang_detect` a la lista de steps a correr sobre cada mensaje entrante, junto con `cleanMessage` u otros. `params` viaja por referencia entre pasos, así que un paso posterior puede leer `params["language"]` sin que `lang_detect` haya tenido que devolver nada más que el texto sin tocar.

También queda disponible el helper `detect()` para uso suelto, fuera del pipeline (por ejemplo desde una notebook o un script de prueba):

```python
from pipeline.steps.lang_detect import detect

detect("Bon dia a tothom!")
# [('ca', 0.94)]
```

---

## Uso sobre los mensajes que ya están en la base (`detectLanguage.py`)

Corre standalone, se conecta directo a `social_media_db` (usa las variables `DB_USER`, `DB_PASSWORD`, `DB_HOST`, `DB_PORT` del `.env`) y actualiza `messages.language_m` / `messages.language_probability_m`.

**1. Ver qué haría, sin escribir nada** (recomendado antes de la primera corrida real, para revisar la distribución de idiomas y decidir si conviene restringir `set_languages`):

```bash
python detectLanguage.py --dry-run
```

Muestra los primeros 5 mensajes y después uno cada 100, con el idioma y probabilidad que les asignaría.

**2. Procesar solo los mensajes pendientes** (`language_m IS NULL`) — es el modo default, pensado para correr periódicamente sobre lo que va entrando:

```bash
python detectLanguage.py
```

**3. Re-procesar TODO, sobreescribiendo lo que ya tenía idioma** — útil si cambian el modelo, agregan la heurística de `zxx`, o restringen `set_languages` y quieren que el histórico quede consistente con el criterio nuevo:

```bash
python detectLanguage.py --force
```

El script commitea cada 500 mensajes (`BATCH_SIZE`) para no perder todo el progreso si algo falla a mitad de camino, y al final imprime cuántos mensajes quedaron con idioma detectado y cuántos sin resultado (texto vacío o error del clasificador).
