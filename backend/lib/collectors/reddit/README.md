# lib/collectors/reddit

[← Volver al índice](../../../../README.md#mapa-de-la-documentación)

El foro es un subreddit, el hilo un post y los mensajes son los comentarios más
el cuerpo del post. Los subreddits se leen de `forum`: `external_id_f` es el
nombre sin el `r/` y `name_f` el que devuelve la fuente.

**No usa `recorrer()`.** Las otras redes caminan un catálogo y abren un hilo por
vez; acá los comentarios llegan ordenados por fecha, con los de un mismo hilo
desparramados a lo largo del año, así que hay que juntarlos en memoria antes de
poder guardar ninguno. Por eso `ejecutar` le pasa su propio recorrido a
`base.correr`, por el parámetro `caminar`, y hereda igual el contrato de las
tres salidas.

## De dónde salen los datos

De [Arctic Shift](https://github.com/ArthurHeitmann/arctic_shift), un archivo de
datos públicos de Reddit mantenido por terceros. No se usa la API de Reddit:
está bloqueada para acceso automatizado y sus listados cortan a los ~1000 items,
así que no llega al pasado (verificado en septiembre de 2026).

**El año de la ventana decide la vía, no el subreddit:**

| Ventana | Vía | Por qué |
|---|---|---|
| Año cerrado | Dump local | No puede cambiar más, y es lo que la fuente recomienda para volumen |
| Año en curso | API | Ningún dump lo tiene todavía |

La comparación es contra el reloj (`elegir_cliente`), no contra un año escrito a
mano. Los dos caminos entran por la interfaz `Cliente` y devuelven el mismo
registro, porque el dump es la respuesta de la API volcada a un archivo.

## Los dumps

Van en `dumps/<año>/`, con el nombre que ya les pone la herramienta de descarga:

```
dumps/2019/r_uruguay_comments.jsonl
dumps/2019/r_uruguay_posts.jsonl
```

**No se versionan** — cientos de MB, estáticos y reproducibles. `dumps/` está en
el `.gitignore` y los archivos se reparten por Drive. La carpeta cae dentro de
`backend/lib`, que ya está montado en el contenedor, así que no hay volumen
nuevo que declarar.

### Cómo bajarlos

Con la [herramienta de descarga](https://arctic-shift.photon-reddit.com/download-tool),
marcando posts y comentarios. Para el año `A`:

- **Start date** — `A-1`-12-31
- **End date** — `A+1`-01-02

El margen de un día a cada lado no es opcional. La ventana del corpus va de
medianoche uruguaya a medianoche uruguaya, o sea de las 03:00 UTC del 1 de enero
a las 03:00 UTC del 1 de enero siguiente, y el `End date` del formulario es
**exclusivo**. Sin margen se pierden el último día del año y las tres primeras
horas del siguiente, y nadie lo nota: el foro se marca completo igual. Lo que
sobra lo descarta `insertar_mensajes`.

### Archivo vacío vs. archivo ausente

Son dos cosas distintas y con consecuencias opuestas:

- **Vacío** es un dump válido: ese subreddit no tuvo nada ese año y el foro
  cierra limpio con cero mensajes.
- **Ausente** hace que el foro se saltee sin tocar su marca, así que ese año
  **nunca queda cubierto**.

Los subreddits que todavía no existían en un año determinado necesitan igual sus
dos archivos vacíos.

## Los subreddits

`uruguay` · `Burises` · `monte_video` · `CharruaDevs` · `Alfajor` · `ROU` ·
`FobalUru` · `roluy` · `MotosUy` · `AutosUy`

Salen del wiki de r/uruguay. Se eligieron por participación, y `ROU` y
`FobalUru` se sumaron después: el primero por volumen —le gana a varios de los
ya incluidos— y el segundo por cobertura temática, porque el fútbol no estaba
representado. Se descartó `gameoveruy` porque solapa con el foro de GameOver
Uruguay, que el proyecto ya recolecta como otra red.

Agregar uno es insertar una fila en `forum` y bajar sus dumps. No se toca código.

## Sobre la procedencia

Arctic Shift no es una vía sancionada por Reddit, igual que los dumps de
Pushshift de los que desciende. Es una decisión metodológica tomada a conciencia
y **tiene que quedar escrita en la tesis**, junto con dos hechos que la
respaldan: el corpus no guarda autor —la tabla `messages` no tiene dónde— y el
archivo refleja los borrados anteriores a su captura, que en una muestra de 2019
eran el 4,3% de los comentarios (medido en septiembre de 2026).

El repositorio de Arctic Shift documenta cómo se recolectaron los datos en
`file_content_explanations.md`. Es la fuente primaria para citar.
