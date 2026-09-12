# lib/scrapers/x

El foro es una **cuenta**, el hilo un **tweet** de esa cuenta y los mensajes las
**respuestas** a ese tweet. Las cuentas se leen de `forum`: `external_id_f` es
el handle —acepta `elpaisuy`, `@elpaisuy` y `x.com/elpaisuy`— y `name_f` el
nombre que devuelve la fuente.

Es la misma forma que las otras redes —canal/video/comentarios en YouTube,
subreddit/post/comentarios en Reddit— así que X no es la rara del conjunto y las
comparaciones entre redes no necesitan asteriscos.

**Usa `recorrer()`.**

## El tweet raíz no es un mensaje

Es publicación de la cuenta, no conversación, y va como `name_t` del hilo —igual
que el título de un video no es un comentario. Las cuentas semilla son medios,
intendencias y organismos: si su texto entrara al corpus, el modelo encontraría
tópicos que son lenguaje de redacción y no habla de nadie.

## El catálogo existe, y está en el conteo de respuestas

`external_rev_t` es el `reply_count` que la fuente declara para cada tweet. Si
no se movió, el hilo está al día y se saltea sin abrirlo.

No hace falta sumarle la fecha del último, como sí en GameOver: allá el conteo
no se mueve si borran uno y entra otro, pero X **recalcula** el conteo en vez de
acumularlo, así que ese caso también lo mueve.

Un hilo con `reply_count` en cero se cierra **sin gastar un solo pedido**. Como
la mayoría de los tweets no tienen respuestas, ahí se va la mayor parte del
catálogo gratis.

El conteo declarado y lo que se baja **no coinciden exactamente**: el de X
incluye respuestas borradas, ocultas o de cuentas protegidas. No importa, porque
la revisión se compara contra la guardada y no contra lo recolectado.

## Qué entra al corpus

Las respuestas de **cualquiera**, sea de donde sea. El corpus es la conversación
alrededor de cuentas uruguayas, no el habla de uruguayos: filtrar por
nacionalidad exigiría leer el perfil de cada uno y llevar registro de quién es
quién, que es justo lo que el esquema evita.

A las respuestas se les saca la ristra de menciones del arranque —`@cuenta @otra`
con la que X abre toda respuesta— porque son ruteo y no contenido. Sin eso el
modelo encontraría «tópicos» que son gente contestándole al mismo.

Los retweets se descartan al parsear, no confiando en ningún operador de
búsqueda: si dejara de aplicarse, el corpus se llenaría de texto ajeno duplicado
sin que nadie lo note.

## Cómo se habla con X

`cliente_sesion.py` usa la API interna del sitio con las cookies de una sesión
iniciada a mano, que se guardan en `x_session.json` (gitignoreado).

| operación | anda por HTTP | cuota |
|---|---|---|
| resolver una cuenta | **sí** | 150 / 15 min |
| respuestas a un tweet | **sí** | 150 / 15 min |
| enumerar los tweets de una cuenta en una ventana | **no** | 50 / 15 min |

La tercera necesita búsqueda, y X la protege con un token que calcula su propio
JavaScript más cookies de Cloudflare. Reimplementar eso es evasión de detección
y no se hace: la vía es un navegador real que los genere por su cuenta.

**Probado el 2026-09-12:** Playwright headless, con las cookies inyectadas en el
contexto y escuchando las respuestas de red, pasa sin que Cloudflare desafíe y
devuelve el mismo JSON. Así que el contenedor no necesita display virtual.

## La cuota manda

50 pedidos cada 15 minutos son **uno cada 18 segundos**: la restricción nunca fue
la pausa de cortesía. Una franja de dos horas da unos 400 pedidos.

Medido: recorrer la timeline de una cuenta hacia atrás hasta 2019 cuesta ~210
pedidos, porque no acepta un rango de fechas. Por eso el catálogo sale de la
búsqueda, que va directo al día pedido.

## Las cuentas semilla

Van en `forum`, cargadas a mano desde «Corpus y foros», igual que los subreddits
y los canales. **El reparto por categoría importa más que cuáles sean**: si los
medios generalistas pesan de más, el corpus termina siendo de gente que sigue
noticias.

El conjunto se reparte entre medios, radios, servicios cotidianos —INUMET, UTE,
OSE, transporte: ahí responde gente común por el corte de luz o el ómnibus que no
vino, que es la mejor corrección al sesgo—, deportes, las intendencias, organismos
del Estado, partidos, cultura y cuentas populares no noticiosas.

Agregar cuentas **después** de haber recolectado una ventana obliga a rehacerla:
si no, los años nuevos quedarían pescados con una red más grande que los viejos y
eso aparece como crecimiento falso de los tópicos.

## Sobre la procedencia

X no tiene ninguna vía sancionada para esto. La API oficial pasó a pago por uso en
febrero de 2026, la búsqueda de archivo completo pide un contrato Enterprise, y el
tier académico no existe desde 2023. El archivo público de Archive Team, que era
la alternativa, dejó de estar disponible para todo el mundo.

Recolectar con una sesión va contra los términos de servicio de X, y a diferencia
de Reddit —donde el proyecto consume un archivo publicado por terceros— acá el que
recolecta es el proyecto. **Es una decisión metodológica tomada a conciencia y
tiene que quedar escrita en la tesis**, junto con el hecho que la respalda: el
corpus no guarda autor, porque `messages` no tiene dónde.

La cuenta que se usa es dedicada al proyecto, no personal.

## Pendiente

- `publicaciones()` en `cliente_sesion.py`: el catálogo por navegador.
- La fila en `social_media`, el alta en `registro.py` y el schedule.
