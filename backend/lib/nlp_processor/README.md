# nlp_processor

**Pendiente.** Librería, no contenedor: la importan `api` y `orchestrator`.

Se encarga de la limpieza de texto, los embeddings y la generación de tópicos.

## Tapón conocido

No puede funcionar hasta que `stop_words` guarde las palabras de verdad: hoy
la tabla solo tiene metadata (fecha, descripción, versión), no la lista. Es
una migración pendiente, no un detalle cosmético.

También vale tener presente la escala: hay ~12,35 M de mensajes de YouTube sin
ninguna versión limpia ni embedding calculado. La primera pasada no es un
trabajo nocturno, es un backfill.
