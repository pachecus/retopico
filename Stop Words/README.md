# Stop Words — Texto informal uruguayo

Filtro de stop words diseñado para texto de redes sociales en español rioplatense (comentarios, tweets, posts). Usa expresiones regulares en lugar de listas exactas para manejar las variantes típicas del lenguaje informal: caracteres repetidos, abreviaciones, slang, etc.

## El problema que resuelve

En texto de redes sociales una misma palabra aparece escrita de muchas formas:

```
"jaja" / "jajajaja" / "jjjajajajajaj" / "jsjsjsja"
"boludo" / "boludoooo" / "bolu"
```

Un diccionario de palabras exactas no alcanza. Este módulo normaliza el texto primero y luego aplica patrones regex que cubren todas las variantes.

## Pipeline

Cada texto pasa por tres etapas en orden:

```
texto original
     │
     ▼
1. Limpieza de ruido      → saca URLs, @menciones, #hashtags, puntuación
     │
     ▼
2. Normalización          → lowercase, saca tildes, colapsa caracteres repetidos (3+)
     │
     ▼
3. Filtrado               → aplica patrones regex (risa, slang) + palabras exactas (español común)
     │
     ▼
lista de tokens útiles
```

### Por qué ese orden

Las URLs se limpian **antes** de normalizar para que `https://` no se mangle a `htps` antes de que el patrón la pueda reconocer.

El colapso de caracteres repetidos aplica solo a **3 o más** repeticiones para no romper palabras válidas del español (`creer`, `selección`, `ll`, `rr`).

## Estructura

```
Stop Words/
├── normalizer.py               ← paso de normalización
├── stop_words.py               ← clase StopWordsFilter
├── test.py                     ← script de prueba
├── sample_texts.txt            ← ejemplos de entrada
└── dictionaries/
    ├── laughter.py             ← jaja, xd, lol, kk...
    ├── slang.py                ← boludo, che, copado, gurí...
    └── spanish_common.py       ← artículos, pronombres, preposiciones...
```

## Uso

```python
import sys
sys.path.insert(0, "ruta/a/Stop Words")

from stop_words import StopWordsFilter

f = StopWordsFilter()
f.filter("jajajaja che boludooo qué copado el partido")
# → ['partido']
```

## Ejecutar el test

Desde dentro de la carpeta `Stop Words/`:

```powershell
cd "Stop Words"
python test.py
```

El script lee `sample_texts.txt` línea por línea y muestra el texto original junto con los tokens que quedan después del filtro.

**Salida esperada:**

```
IN:  jajajaja che qué copado el partido de hoy
OUT: ['partido', 'hoy']

IN:  xd xd xd tremendo goool
OUT: ['tremendo', 'gol']
```

## Agregar nuevas stop words

Cuando corrés el filtro con datos reales y ves tokens que no aportan significado, los agregás al diccionario correspondiente:

- **Expresión con variantes** (`re bueno`, `dale`, `tá`) → agregá un patrón regex en `dictionaries/slang.py` o creá un nuevo archivo en `dictionaries/`
- **Palabra exacta común** (`igual`, `capaz`) → agregala al set `WORDS` en `dictionaries/spanish_common.py`

Después de agregar, volvé a correr `test.py` para verificar.

## Agregar nuevas stop words

Agregue un archivo que busque
https://github.com/Alir3z4/stop-words/blob/master/spanish.txt
y hice que spanish_common.py las tome de ahi
