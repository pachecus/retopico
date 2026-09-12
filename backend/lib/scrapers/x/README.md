# lib/scrapers/x

El foro es un **departamento**, el hilo un **día** y los mensajes son los tweets
que esa gente escribió ese día. Los departamentos se leen de `forum`:
`external_id_f` es el nombre —`Montevideo`, `Sin especificar`— y se compara sin
distinguir mayúsculas.

**Usa `recorrer()`**, a diferencia de Reddit. La unidad que se le pide a X es
exactamente el par que se guarda —la gente de un departamento en un día—, así
que el hilo se cierra apenas termina su consulta.

## Por qué el hilo es un día

En las otras cuatro redes el hilo es una conversación. Acá no se puede: nosotros
bajamos los tweets **de nuestra población**, y cuando alguien le responde a un
medio o a un extranjero la raíz de esa conversación no es nuestra. Tendríamos un
solo lado del diálogo, cientos de miles de hilos de un mensaje y sin título.

Agrupar por día es ser literal sobre lo que se puede observar. El costo es que
nada que cuente «por hilo» es comparable con las otras redes, y que `thread_dt`
pasaría a significar «tópicos por departamento y día».

**Está pendiente de medir** qué fracción de los tweets recolectados comparte
`conversation_id` con otro tweet también recolectado. Si da alto, la decisión se
reabre.

## Cómo se saltea sin catálogo

X no dice cuántos tweets tiene un día antes de pedirlo, así que no hay catálogo
del que sacar `external_rev_t`. En vez de eso, `hilos()` **enumera** los días del
año y declara cerrado todo el que ya pasó: un día terminado no puede recibir
tweets nuevos, que es lo mismo que ya afirma `ventana_del_corpus` cuando dice que
un año cerrado cierra de verdad.

Así saltear un día ya bajado cuesta **cero pedidos**. Lo que no se detecta son
los borrados posteriores; se asume a propósito.

## La población

No sale de `forum` ni de ningún archivo: se arma contra X en cada ventana.

> Cuentas que respondieron o mencionaron a un conjunto semilla de cuentas
> uruguayas **durante esa ventana**, y cuyo perfil declara Uruguay.

Se rearma por ventana para que el corpus no envejezca: quien se hizo cuenta en
2023 entra en la ventana 2023. Lo que **no** se toca entre ventanas es el
conjunto semilla — agregarle cuentas después obligaría a recolectar de nuevo los
años ya hechos, porque si no los nuevos quedarían pescados con una red más
grande y eso aparece como crecimiento falso de los tópicos.

Las semillas quedan **afuera** del corpus: son el instrumento para encontrar
gente, no parte de él. Una cuenta institucional publica comunicados, no conversa.

Como armarla cuesta miles de pedidos, el cliente la cachea por ventana y tiene
que ser reanudable.

## Qué se recolecta y qué no

Se obtienen las respuestas que **escribe** la población, porque una respuesta es
un tweet como cualquier otro. No se obtienen las que **recibe** de gente de
afuera: no son habla uruguaya. Las de adentro llegan por su propia cuenta.

Los retweets se descartan en el cliente: son texto ajeno copiado tal cual, y si
entraran el `Counter` de `insertar_mensajes` conservaría fielmente cada copia.

## Lo que hay que verificar contra datos reales

`cliente.py` decide quién es uruguayo y de qué departamento con una tabla
heurística sobre el texto libre del perfil. Se hace en dos pasos —primero la
nacionalidad con señales inequívocas, después el departamento— porque «Florida»
a secas es Estados Unidos mucho más seguido que Uruguay.

`Usuario` conserva el texto crudo justamente para poder auditar la clasificación
después. Dos cosas a medir con el primer año bajado:

- Qué porcentaje cae en `Sin especificar`. Es probable que sea el grupo más
  grande, y ahí parte de la ventaja de partir por departamento se pierde.
- Qué cuentas aportan más volumen, para detectar institucionales chicas que se
  hayan colado en la población.

## Sobre la procedencia

X no tiene ninguna vía sancionada para esto. La API oficial pasó a pago por uso
en febrero de 2026, la búsqueda de archivo completo pide un contrato Enterprise,
y el tier académico no existe desde 2023. El archivo público de Archive Team, que
era la alternativa, dejó de estar disponible.

Recolectar con una sesión va contra los términos de servicio de X, y a diferencia
de Reddit —donde el proyecto consume un archivo publicado por terceros— acá el
que recolecta es el proyecto. **Es una decisión metodológica tomada a conciencia
y tiene que quedar escrita en la tesis**, junto con el hecho que la respalda: el
corpus no guarda autor, porque la tabla `messages` no tiene dónde.

La cuenta que se usa es dedicada al proyecto, no personal.

## Pendiente

- `cliente_sesion.py`, que es lo que habla con X. Sin él `ejecutar` levanta
  `ImportError`, a propósito: es preferible a registrar un scraper que no corre.
- La fila en `social_media`, el alta en `registro.py` y el schedule de las 11:00.
