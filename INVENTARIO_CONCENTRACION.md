# Inventario: lift → concentración

Rama: `chore/refactor-concentracion` · Fecha: 2026-11-29 · Estado: **validado y aplicado** (las seis propuestas de abajo, tal como están)

Es la tabla "texto de hoy → texto nuevo" del cambio de nombre de la métrica de
`assignment_coverage`. Igual que [INVENTARIO_NOMBRES.md](INVENTARIO_NOMBRES.md):
fuera de lo que figura acá no se cambia nada, y nada cambia lo que se calcula
ni lo que se muestra, sólo cómo se llama.

## Criterio

| Hoy | Nuevo |
|---|---|
| lift, lift crudo | concentración |
| lift normalizado | concentración ajustada |
| techo del lift | techo de la concentración |
| "el normalizado" (como sustantivo) | "la ajustada" |
| "el crudo" (cuando se contrasta con el normalizado) | "la concentración sin ajustar" |
| Lift norm. (columnas angostas) | Conc. ajust. |

**Cambia sólo el texto**: lo que se ve en pantalla, las guías, los README, la
descripción del método en la base, y los comentarios y docstrings en prosa,
para que el código se lea con las mismas palabras que la pantalla.

**No cambia ningún nombre del código ni de los datos**:

- Los campos que guarda el resultado y devuelve la API: `value`, `lift`,
  `lift_max` y `lift_normalized`. Están en las 292 evaluaciones de la base, en
  las fichas exportadas e importadas y en la copia de ClusterUY.
- Las claves internas del frontend que salen de esos campos (`row["lift"]`,
  `METRICS["lift_normalized"]`, las columnas `lift_norm` y `lift` del Dashboard).
- Los identificadores: `LIFT_RANDOM`, `_lift_card`, `_normalized`, las variables
  `lift` y `lift_max`.
- `RESULTS_VERSION` ni la nota de versiones de `manager.py`, que es historia y
  nombra campos.

Donde un texto nombra un campo entre comillas invertidas (`lift_normalized`),
el campo queda y la prosa de alrededor cambia.

---

## Parte A — Frontend (lo que se ve)

### `components/calidad_topicos.py`

| Dónde | Hoy | Nuevo |
|---|---|---|
| `ALERTS["random"]`, explicación | lift normalizado < 0: sus mensajes usan sus palabras menos que un mensaje cualquiera. | concentración ajustada < 0: sus mensajes usan sus palabras menos que un mensaje cualquiera. |
| `METRICS["lift_normalized"]` | Lift normalizado | Concentración ajustada |
| `METRICS["lift"]` | Lift de cobertura | Concentración |
| `METHOD_HINTS["assignment_coverage"]` | lift crudo · 1 = azar · más es mejor | concentración · 1 = azar · más es mejor |
| `METHOD_HINTS["lift_normalized"]` | … · más es mejor · mide concentración: leelo junto con el uso · … | … · más es mejor · leelo junto con el uso · … **(1)** |
| `topic_hover` (hover del Sankey) | lift normalizado 0.123 | concentración ajustada 0.123 |

Las etiquetas de `METRICS` también aparecen en la tabla de resumen de la
pestaña Calidad, en el selector de color del Sankey y en el título de la
tarjeta sin calcular de Tópicos.

### `pages/Topicos.py`

| Dónde | Hoy | Nuevo |
|---|---|---|
| Docstring del módulo | coherencia contra lift normalizado | coherencia contra concentración ajustada |
| Resumen de evaluaciones (`_headline`) | lift normalizado · … · lift crudo 2.41 | concentración ajustada · … · concentración 2.41 |
| Ayuda de "Incluir el grupo de mensajes sin tópico" | …al gráfico de coherencia contra lift normalizado… | …al gráfico de coherencia contra concentración ajustada… |
| Tarjeta de la asignación, título | Lift normalizado · por mensaje | Concentración ajustada · por mensaje |
| Tarjeta, leyenda de outliers | …fuera del lift y del uso | …fuera de la concentración y del uso |
| Tarjeta, leyenda de abajo | lift crudo · mediana … · media … · ponderada … | concentración · mediana … · media … · ponderada … |
| Gráfico, subtítulo | Coherencia contra lift normalizado | Coherencia contra concentración ajustada |
| Gráfico, eje y hover | Lift normalizado / Lift / Techo del lift | Concentración ajustada / Concentración / Techo de la concentración |
| Gráfico, línea punteada | lift = azar | concentración = azar |
| Gráfico, leyenda | **NPMI alta y lift bajo** … **NPMI baja y lift alto** … El lift normalizado llega hasta 1… | **NPMI alta y concentración baja** … **NPMI baja y concentración alta** … La concentración ajustada llega hasta 1… |
| Tabla de tópicos, columnas | Lift normalizado / Lift / Techo del lift | Concentración ajustada / Concentración / Techo de la concentración **(2)** |
| Ayuda de "Lift normalizado" | …entre el azar (0) y el techo de su lift (1)… Mide concentración, no uso: se lee con «Cobertura cero». | …entre el azar (0) y el techo de su concentración (1)… No mide uso: se lee con «Cobertura cero». **(1)** |
| Ayuda de "Techo del lift" | El lift más alto que puede tener… | La concentración más alta que puede tener… |
| `ALERT_COLUMN["random"]` | Lift normalizado | Concentración ajustada (es la columna que se pinta) |

Los nombres de las columnas de la tabla también son los del CSV que baja el
botón de la tabla.

### `pages/Comparar.py`

| Dónde | Hoy | Nuevo |
|---|---|---|
| Par del gráfico (selector) | Coherencia contra lift normalizado | Coherencia contra concentración ajustada |
| Ayuda de la columna Outliers | No entran en el lift normalizado global. | No entran en la concentración ajustada global. |
| Leyenda de la tabla | …o un lift normalizado de un resultado anterior a la versión 3… | …o una concentración ajustada de un resultado anterior a la versión 3… |
| Título del eje (`AXIS_TITLES`) | Lift norm. | Conc. ajust. |
| Columna del CSV | `lift_crudo` | **Queda `lift_crudo`** **(3)** |

### `pages/Dashboard.py`

| Dónde | Hoy | Nuevo |
|---|---|---|
| Columna | lift norm. | conc. ajust. |
| Su ayuda | assignment_coverage: lift normalizado, hasta 1 (techo)… | assignment_coverage: concentración ajustada, hasta 1 (techo)… |
| Ayuda de outliers | No entran en el lift ni en las demás métricas globales… | No entran en la concentración ni en las demás métricas globales… |
| Columna | lift | concentración |
| Su ayuda | assignment_coverage: el lift crudo, cobertura de los mensajes por su tópico contra el azar (1)… | assignment_coverage: la concentración sin ajustar, cobertura de los mensajes por su tópico contra el azar (1)… |

### `components/guia_metricas.py`

| Dónde | Hoy | Nuevo |
|---|---|---|
| Pares para leer juntos | **Coherencia con lift normalizado.** … el lift normalizado, si esas palabras se concentran… por eso el lift se lee además con la cobertura cero. | **Coherencia con concentración ajustada.** … la concentración ajustada, si esas palabras se concentran… por eso la concentración se lee además con la cobertura cero. |
| Título de la ficha | Cobertura de la asignación (lift) | Cobertura de la asignación (concentración) |
| "Cómo se calcula" | El lift es cobertura / base… (el lift de un tópico cuyas palabras…), y el **lift normalizado** es (lift − 1) / (techo − 1). El global es el normalizado de cada tópico… | La concentración es cobertura / base… (la concentración de un tópico cuyas palabras…), y la **concentración ajustada** es (concentración − 1) / (techo − 1). El global es la ajustada de cada tópico… |
| "Escala" | Lift normalizado: 1 es el techo… El lift crudo va de 0 en adelante… | Concentración ajustada: 1 es el techo… La concentración sin ajustar va de 0 en adelante… |
| "Cómo leerla" | Se mira el normalizado: el crudo crece… El normalizado mide **concentración**: un tópico puede dar alto aunque pocos de sus mensajes usen sus palabras… | Se mira la ajustada: la concentración sin ajustar crece… La ajustada mide cuánto se concentran sus palabras, **no cuánto se usan**: un tópico puede dar alto aunque pocos de sus mensajes usen sus palabras… **(1)** |
| "Límites" | Los tópicos con muy pocos mensajes dan un normalizado ruidoso (alerta «Marginal»). | Los tópicos con muy pocos mensajes dan una ajustada ruidosa (alerta «Marginal»). Apareció al aplicar: sigue el criterio de la primera tabla. |

### `components/guia_comparar.py`

| Hoy | Nuevo |
|---|---|
| NPMI (0) y lift normalizado (0) | NPMI (0) y concentración ajustada (0) |
| (una coherencia, la diversidad, el lift normalizado) | (una coherencia, la diversidad, la concentración ajustada) |

### Comentarios y docstrings del frontend

Con el mismo criterio: los de `calidad_topicos.py` (umbral `LIFT_RANDOM`,
alerta "random", `metric_colors`), `Topicos.py` (`_headline`, `_summary`,
`_lift_card`, `_quality_scatter`), `comparar.py` (`GLOBAL_FIELD`,
`global_value`) y `Comparar.py` (columnas de porcentaje).

### Tests del frontend

Ningún test busca estos textos: los tres que dicen `lift` usan las claves de
las filas, que no cambian. No se espera tocar ninguno.

## Parte B — Backend y documentación

| Dónde | Qué cambia |
|---|---|
| `lib/evaluation/methods/assignment_coverage.py`, docstring del módulo y de `_normalized` | La prosa ("El **lift** es…", "el lift crudo infla…", "su lift es 0/0…") pasa a concentración y concentración ajustada. Las fórmulas siguen con los nombres de los campos (`lift_max(k) = …`, `lift_normalized = …`) y se agrega una línea: "En el resultado se guardan como `lift`, `lift_max` y `lift_normalized`". |
| `lib/evaluation/README.md` | La fila de `assignment_coverage` en la tabla de métodos (los campos quedan, la prosa cambia), la nota de la versión 3 ("el lift normalizado" → "la concentración ajustada (`lift_normalized`)") y la del tópico sin palabras. |
| `lib/evaluation/README.md`, SQL del catálogo | `'…contra una asignación al azar (lift).'` → `'…contra una asignación al azar (concentración).'` |
| `tests/referencias/catalogos.json` | Se regenera: el diff tiene que ser sólo esa descripción. |
| `lib/nlp_processor/models/README.md:192` | "la diversidad, la similitud y el lift" → "…y la concentración". |
| `frontend/README.md` (Comparar) | "lift normalizado" → "concentración ajustada" (dejando `global.lift_normalized`), "lift crudo" → "concentración sin ajustar", y la línea de azar de la tabla de gráficos. |

## Fuera del repo, al desplegar

La descripción del método está en una fila de la base que se cargó a mano con
el SQL del README, así que hay que cambiarla en las dos bases. En la de prueba,
`preparar_base.sh` saltea el catálogo si ya está cargado, y
`db/test_catalogos_y_corpus.py` compara la base contra el README.

```sql
UPDATE evaluation_method
   SET desc_em = 'Cobertura de los mensajes por las palabras de su tópico, contra una asignación al azar (concentración).'
 WHERE name_em = 'assignment_coverage';
```

| Base | Cuándo |
|---|---|
| `social_media_db` (stack real) | Al desplegar. Va como paso en [ACTUALIZACION.md](ACTUALIZACION.md). |
| `social_media_test` (`mariadb_test`) | Antes de correr la suite del backend con el cambio. |

La copia de ClusterUY no necesita nada: no muestra estos textos y los campos no
cambian.

## Lo que se validó

Se aceptaron las seis propuestas. Quedan como referencia:

1. **El criterio** de la primera tabla, en especial "la ajustada" como
   sustantivo y "concentración sin ajustar" cuando se contrasta.
2. **(1) Las tres frases que hoy dicen "mide concentración"**: con el nombre
   nuevo quedarían "la concentración ajustada mide concentración". Propongo
   reescribirlas como está en las tablas, diciendo que no mide uso. Es lo único
   que no es una sustitución directa.
3. **(2) "Techo de la concentración"** como columna de la tabla de Tópicos: es
   largo al lado de "NPMI pond." o "Propias". La alternativa es "Techo conc.".
4. **(3) La columna `lift_crudo` del CSV de Comparar.** Propongo dejarla, como
   los campos de la API: es el formato de un archivo que alguien puede estar
   leyendo con un script. La alternativa es `concentracion`.
5. **"Conc. ajust."** como abreviatura en el eje de Comparar y en la columna
   del Dashboard.
6. **Los comentarios y docstrings**: propongo cambiarlos con el mismo criterio.
   La alternativa es dejarlos, y el código quedaría hablando de lift con la
   pantalla diciendo concentración.
