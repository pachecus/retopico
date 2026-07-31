# cleanMessage.py

Toma los mensajes crudos de la tabla `messages`, los pasa por el pipeline de `StopWordsFilter` y escribe el resultado en el campo `clean_message_m`.

Está pensado para correr **después** de `insertScrap.py`, que inserta los mensajes con `clean_message_m = NULL`.

## Ubicación esperada

```
proyecto/
├── normalizer.py
├── stop_words.py
├── dictionaries/
│   ├── laughter.py
│   ├── slang.py
│   └── spanish_common.py
└── scraping/
    └── cleanMessage.py   ← acá
```

El script sube un nivel automáticamente para encontrar `stop_words.py` y sus dependencias.

## Requisitos

Las mismas variables de entorno que usa `insertScrap.py` y `menu.py`:

```env
DB_USER=...
DB_PASSWORD=...
DB_HOST=...
DB_PORT=...
```

## Uso

```bash
# Solo procesa mensajes con clean_message_m NULL o vacío (modo normal)
python cleanMessage.py

# Re-procesa todos los mensajes, sobreescribiendo lo que ya tenían
python cleanMessage.py --force

# Muestra qué haría sin tocar la DB
python cleanMessage.py --dry-run

# Se pueden combinar
python cleanMessage.py --force --dry-run
```

## Pipeline interno

Cada `message_m` pasa por tres etapas en orden:

```
message_m (texto crudo)
       │
       ▼
1. Limpieza de ruido     → saca URLs, @menciones, #hashtags, puntuación
       │
       ▼
2. Normalización         → lowercase, saca tildes, colapsa caracteres repetidos (3+)
       │
       ▼
3. Filtrado              → patrones regex (risa, slang) + palabras exactas (español común)
       │
       ▼
clean_message_m (tokens útiles unidos por espacio)
```

Para más detalle sobre cada etapa ver el README de `Stop Words/`.

## Comportamiento ante errores

Los mensajes se escriben en lotes de 500 con commit intermedio. Si un lote falla se hace rollback de ese lote y el script sigue con el siguiente, sin perder lo ya guardado.

Si un mensaje individual falla al filtrarse (excepción en `StopWordsFilter`), se guarda como string vacío y se cuenta como error. Al final se imprime el total:

```
✅  Listo. 2980/3000 mensajes limpiados. (20 errores)
```

## Resetear clean_message_m

Para volver a dejar todos los mensajes pendientes de limpiar:

```sql
UPDATE messages SET clean_message_m = NULL;
```

Después se puede volver a correr `cleanMessage.py` normalmente (sin `--force`).