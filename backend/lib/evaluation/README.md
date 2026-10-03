# evaluation

Evaluación de los tópicos que genera un run de modelo. Librería pura: **no toca
la base**. El orquestador de procesamiento arma la entrada con `crud`, llama al
gestor y guarda lo que devuelve en `evaluation.results_ev`.

```
orchestrators/processing      toma un evaluation en READY → RUNNING
   │  crud: carga sólo lo que el método pide en `requires`
   ▼
manager.evaluate(key, data)   busca el método, lo corre, valida y arma el sobre
   │
   ▼
methods/*.py                  funciones puras (data, params) -> dict
```

## Métodos

| `name_em` | Pide | Qué mide |
|---|---|---|
| `source_flow` | `topics`, `source_counts` | Mensajes por red y foro en cada tópico, y qué tan repartido está cada tópico entre redes (entropía normalizada). Alimenta el Sankey de la página de Tópicos. |
| `topic_diversity` | `topics` | Proporción de palabras únicas entre las top 10 de todos los tópicos (Dieng et al., 2020). Baja = los tópicos se pisan. |
| `coherence_npmi` | `topics`, `texts` | NPMI promedio entre las top 10 palabras de cada tópico, sobre los textos del run (gensim). De -1 a 1; 0 es azar. Alta = las palabras del tópico aparecen juntas. |
| `coherence_cv` | `topics`, `texts` | Lo mismo con la C_V de Röder et al. (2015), de 0 a 1. Más lenta; sirve para contrastar con la NPMI. |
| `assignment_coverage` | `topics`, `assignments`, `texts` | Qué fracción de las palabras de cada mensaje está en el top de su tópico, comparada con la de un mensaje al azar. `value` es el lift: 1 = igual que asignar al azar. También cuenta los mensajes que otro tópico cubriría mejor. |

Coherencia y diversidad se leen juntas: un modelo puede tener buena coherencia
repitiendo las mismas palabras en todos los tópicos. Ninguna tiene un umbral
absoluto de "bueno"; sirven para comparar runs sobre el mismo corpus.

Dependencias propias en `requirements.txt` (hoy, gensim), que instala el
Dockerfile de `orchestrators/processing`.

## Agregar un método

1. Un archivo en `methods/` con una función `(data: EvaluationInput, params: dict) -> dict`
   decorada con `@method("clave", requires={...}, params={...})`.
2. Su import al final de `methods/__init__.py`.
3. Su fila en `evaluation_method`, con `name_em` igual a la clave.

Lo que devuelve el método es `{"global": {...}, "per_topic": {...}, "detail": {...}}`
(los dos últimos, opcionales). Versión, fecha y parámetros los agrega el gestor.

**Variantes.** `evaluation_method` no tiene columna de parámetros, así que una
variante (otro `top_n`, otro juez) es otra clave con sus parámetros fijos en el
código. Se pueden apilar decoradores sobre la misma función.

## Forma de `results_ev`

```json
{
  "version": 1,
  "method": "topic_diversity",
  "params": {"top_n": 10},
  "date": "2026-09-25T14:30:00-03:00",
  "global": {"value": 0.41, "unique_words": 82, "total_words": 200, "topics": 20},
  "per_topic": {"541": {"exclusive_words": 3, "shared_words": ["gente", "años"]}},
  "detail": {"most_shared": [{"word": "gente", "topics": 15}]}
}
```

Si la evaluación falla, en lugar de `global`/`per_topic`/`detail` va `error`
con el motivo.

## De dónde salen las palabras

De `dynamic_topics.keywords_dt` (`[[palabra, peso], ...]`), que las guarda
completas: `topic_words` las toma de ahí. Los tópicos guardados antes de que
existiera esa columna la tienen en NULL, y para esos las palabras siguen saliendo
de `name_dt` (concatenadas con `", "` y cortadas a 100 caracteres): las separa
`parse_topic_name`, que descarta la última si vino cortada (termina en `...`).

No se sacan de `name_dt` cuando hay `keywords_dt` porque `name_dt` puede ser un
nombre legible y no la lista de palabras: el tópico -1 de BERTopic se llama "Sin
tópico".

## Alta en el catálogo

```sql
INSERT INTO evaluation_method (name_em, desc_em) VALUES
  ('source_flow', 'Mensajes por red y foro en cada tópico, y su reparto entre redes. Alimenta el Sankey.'),
  ('topic_diversity', 'Proporción de palabras únicas entre las top 10 de todos los tópicos.');

INSERT INTO evaluation_method (name_em, desc_em) VALUES
  ('coherence_npmi', 'Coherencia NPMI de las top 10 palabras de cada tópico sobre los textos del run. De -1 a 1.'),
  ('coherence_cv', 'Coherencia C_V de las top 10 palabras de cada tópico sobre los textos del run. De 0 a 1.'),
  ('assignment_coverage', 'Cobertura de los mensajes por las palabras de su tópico, contra una asignación al azar (lift).');
```
