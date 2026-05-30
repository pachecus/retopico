# Database Schema Documentation

## Overview

Base de datos para almacenar datos de redes sociales y resultados de topic modeling. Permite rastrear mensajes de diferentes plataformas, aplicar modelos de topic modeling y analizar la distribución de tópicos en el tiempo.

## Diagrama de Relaciones

```
social_media (1) ─── (N) forum
                             | (1)
                             │
                             └─── (N) messages (N) ─── (N) dynamic_topics
                                                             │ (N)
                                                             |
                                                             |
                                                             |
run (1) ────────────────────────── (N) dynamic_topics (N)────┘
```

## Tablas

### 1. `social_media`
**Propósito:** Almacena los nombres de las redes sociales de las que se recopilan datos.

| Campo | Tipo | Descripción |
|-------|------|-------------|
| `id_sm` | INT (PK, AUTO_INCREMENT) | ID único de la red social |
| `name_sm` | VARCHAR(20) | Nombre de la red social (ej: "Reddit", "Facebook", "X", "YouTube") |

---

### 2. `forum`
**Propósito:** Almacena foros/comunidades/canales dentro de cada red social.

| Campo | Tipo | Descripción |
|-------|------|-------------|
| `id_f` | INT (PK, AUTO_INCREMENT) | ID único del foro |
| `id_sm` | INT (FK) | Referencia a la red social |
| `name_f` | VARCHAR(20) | Nombre del foro/comunidad (ej: "r/Uruguay", "Forobolso") |
| `last_update_f` | TIMESTAMP | Última fecha de actualización de datos del foro |

---

### 3. `messages`
**Propósito:** Almacena los mensajes/publicaciones recopilados con versiones original y limpia.

| Campo | Tipo | Descripción |
|-------|------|-------------|
| `id_m` | BIGINT (PK, AUTO_INCREMENT) | ID único del mensaje |
| `id_f` | INT (FK) | Referencia al foro donde fue publicado |
| `message_m` | VARCHAR(500) | Texto original del mensaje |
| `clean_message_m` | VARCHAR(500) | Texto limpio (sin stopwords, normalizado) |
| `date_m` | TIMESTAMP | Fecha de publicación del mensaje |

---

### 4. `run`
**Propósito:** Registra cada ejecución de un experimento de topic modeling.

| Campo | Tipo | Descripción |
|-------|------|-------------|
| `id_r` | INT (PK, AUTO_INCREMENT) | ID único de la ejecución |
| `date_r` | TIMESTAMP | Fecha de ejecución del modelo |
| `desc_r` | VARCHAR(500) | Descripción del experimento (parámetros, configuración, etc.) |
| `topic_qtty_r` | INT | Número de tópicos generados en este run |

---

### 5. `dynamic_topics`
**Propósito:** Almacena los tópicos generados en cada ejecución del modelo de topic modeling.

| Campo | Tipo | Descripción |
|-------|------|-------------|
| `id_dt` | INT (PK, AUTO_INCREMENT) | ID único del tópico |
| `id_r` | INT (FK) | Referencia al run/ejecución |
| `name_dt` | VARCHAR(100) | Nombre/descripción del tópico (palabras clave principales) |

---

### 6. `message_dt`
**Propósito:** Tabla de unión que relaciona mensajes con tópicos y su probabilidad de pertenencia.

| Campo | Tipo | Descripción |
|-------|------|-------------|
| `id_m` | BIGINT (FK) | Referencia al mensaje |
| `id_dt` | INT (FK) | Referencia al tópico |
| `probability_md` | FLOAT | Probabilidad de que el mensaje pertenezca a este tópico (0-1) |

**Nota:** `(id_m, id_dt)` forma la clave primaria compuesta.

---

## Queries Útiles

### Exploración General

#### 1. Ver todas las redes sociales y sus foros
```sql
SELECT sm.name_sm, f.name_f, f.last_update_f
FROM social_media sm
LEFT JOIN forum f ON sm.id_sm = f.id_sm
ORDER BY sm.name_sm, f.name_f;
```

#### 2. Contar mensajes por red social y foro
```sql
SELECT sm.name_sm, f.name_f, COUNT(m.id_m) as message_count
FROM social_media sm
LEFT JOIN forum f ON sm.id_sm = f.id_sm
LEFT JOIN messages m ON f.id_f = m.id_f
GROUP BY sm.id_sm, f.id_f
ORDER BY sm.name_sm, message_count DESC;
```

#### 3. Ver resumen de todos los runs realizados
```sql
SELECT 
    id_r,
    DATE_FORMAT(date_r, '%Y-%m-%d %H:%i') as fecha_ejecucion,
    topic_qtty_r,
    desc_r
FROM run
ORDER BY date_r DESC;
```

---

### Análisis de Tópicos

#### 4. Ver tópicos de un run específico
```sql
SELECT id_dt, name_dt
FROM dynamic_topics
WHERE id_r = 1
ORDER BY id_dt;
```

#### 5. Ver distribución de probabilidades de mensajes en tópicos (para un run específico)
```sql
SELECT 
    dt.id_dt,
    dt.name_dt,
    COUNT(md.id_m) as mensaje_count,
    AVG(md.probability_md) as avg_probability,
    MAX(md.probability_md) as max_probability,
    MIN(md.probability_md) as min_probability
FROM dynamic_topics dt
LEFT JOIN message_dt md ON dt.id_dt = md.id_dt
WHERE dt.id_r = 1
GROUP BY dt.id_dt
ORDER BY mensaje_count DESC;
```

#### 6. Mensajes principales de un tópico (con mayor probabilidad)
```sql
SELECT 
    m.id_m,
    m.message_m,
    md.probability_md,
    f.name_f,
    m.date_m
FROM message_dt md
JOIN messages m ON md.id_m = m.id_m
JOIN forum f ON m.id_f = f.id_f
WHERE md.id_dt = 1
ORDER BY md.probability_md DESC
LIMIT 10;
```

---

### Análisis Temporal

#### 7. Evolución de mensajes por mes
```sql
SELECT 
    DATE_TRUNC(m.date_m, MONTH) as mes,
    COUNT(*) as total_mensajes
FROM messages m
GROUP BY DATE_TRUNC(m.date_m, MONTH)
ORDER BY mes DESC;
```

**Nota:** Usar `DATE_FORMAT()` en lugar de `DATE_TRUNC()` si estás en MySQL < 8.0:
```sql
SELECT 
    DATE_FORMAT(m.date_m, '%Y-%m') as mes,
    COUNT(*) as total_mensajes
FROM messages m
GROUP BY DATE_FORMAT(m.date_m, '%Y-%m')
ORDER BY mes DESC;
```

#### 8. Foros con actualizaciones más recientes
```sql
SELECT 
    f.name_f,
    sm.name_sm,
    f.last_update_f,
    DATEDIFF(NOW(), f.last_update_f) as dias_desde_actualizacion
FROM forum f
JOIN social_media sm ON f.id_sm = sm.id_sm
ORDER BY f.last_update_f DESC;
```

---

### Búsquedas y Filtrados

#### 9. Buscar mensajes por palabra clave (en texto limpio)
```sql
SELECT 
    m.id_m,
    m.clean_message_m,
    f.name_f,
    m.date_m
FROM messages m
JOIN forum f ON m.id_f = f.id_f
WHERE m.clean_message_m LIKE '%palabra%'
ORDER BY m.date_m DESC
LIMIT 20;
```

#### 10. Mensajes de un foro específico asignados a tópicos (un run específico)
```sql
SELECT 
    m.id_m,
    m.message_m,
    dt.name_dt,
    md.probability_md
FROM messages m
JOIN forum f ON m.id_f = f.id_f
JOIN message_dt md ON m.id_m = md.id_m
JOIN dynamic_topics dt ON md.id_dt = dt.id_dt
WHERE f.id_f = 1 AND dt.id_r = 1
ORDER BY md.probability_md DESC;
```

#### 11. Comparar distribución de tópicos entre dos runs
```sql
SELECT 
    dt1.name_dt,
    COUNT(md1.id_m) as count_run1,
    COUNT(md2.id_m) as count_run2
FROM dynamic_topics dt1
LEFT JOIN message_dt md1 ON dt1.id_dt = md1.id_dt
LEFT JOIN dynamic_topics dt2 ON dt1.name_dt = dt2.name_dt AND dt2.id_r = 2
LEFT JOIN message_dt md2 ON dt2.id_dt = md2.id_dt
WHERE dt1.id_r = 1
GROUP BY dt1.id_dt
ORDER BY count_run1 DESC;
```

---

### Mantenimiento y Análisis

#### 12. Identificar mensajes sin asignar a tópicos (huérfanos)
```sql
SELECT m.id_m, m.message_m, f.name_f
FROM messages m
JOIN forum f ON m.id_f = f.id_f
WHERE m.id_m NOT IN (SELECT DISTINCT id_m FROM message_dt)
LIMIT 20;
```

#### 13. Estadísticas generales de la base de datos
```sql
SELECT 
    (SELECT COUNT(*) FROM social_media) as total_redes,
    (SELECT COUNT(*) FROM forum) as total_foros,
    (SELECT COUNT(*) FROM messages) as total_mensajes,
    (SELECT COUNT(*) FROM run) as total_runs,
    (SELECT COUNT(*) FROM dynamic_topics) as total_topics;
```

#### 14. Calidad de asignación de tópicos (promedio de probabilidades)
```sql
SELECT 
    dt.id_r,
    r.desc_r,
    AVG(md.probability_md) as avg_probability,
    MIN(md.probability_md) as min_probability,
    MAX(md.probability_md) as max_probability,
    STDDEV(md.probability_md) as std_probability
FROM message_dt md
JOIN dynamic_topics dt ON md.id_dt = dt.id_dt
JOIN run r ON dt.id_r = r.id_r
GROUP BY dt.id_r
ORDER BY r.date_r DESC;
```

---

## Notas Importantes

- **VARCHAR(500):** Los campos de mensajes pueden necesitar aumentarse si hay textos más largos
- **TIMESTAMP:** Las fechas se registran automáticamente con `DEFAULT CURRENT_TIMESTAMP`
- **Embedings:** Hay un comentario en `messages` sobre embedings futuro; considera agregar una tabla separada si necesitas almacenarlos
- **Probabilidades:** La tabla `message_dt` permite que un mensaje esté asociado a múltiples tópicos con diferentes probabilidades
- **Índices:** Para mejorar el rendimiento de queries, considera agregar índices en campos de búsqueda frecuente:
  ```sql
  CREATE INDEX idx_messages_date ON messages(date_m);
  CREATE INDEX idx_messages_forum ON messages(id_f);
  CREATE INDEX idx_message_dt_probability ON message_dt(probability_md);
  ```
