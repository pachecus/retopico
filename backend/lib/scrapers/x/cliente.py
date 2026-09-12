"""
El contrato con la fuente y el parseo que no depende de cómo se la consulte.

X no tiene catálogo: no hay nada que diga «este hilo tiene N mensajes». Por eso
el `Cliente` no expone un catálogo sino dos cosas — quiénes son los uruguayos de
esta ventana, y qué escribió cada uno dentro de ella—, y el adaptador arma los
días con eso.

`adaptador.py` no sabe si detrás hay una sesión de X, un archivo o una prueba.
"""

import re
from datetime import datetime, timedelta, timezone
from typing import Iterable, NamedTuple, Protocol

Ventana = tuple[datetime, datetime]

# Montevideo es UTC-3 todo el año desde 2015: no hay horario de verano. Es el
# mismo desfasaje con el que `crud.ventana_del_corpus` arma los bordes del año,
# y tiene que seguir siéndolo para que el primer y el último día no queden
# partidos.
OFFSET_UY = timedelta(hours=3)

# Los ids de X llevan el timestamp adentro (snowflake): los 41 bits altos son
# milisegundos desde esta época. Sirve para fechar un tweet sin pedirle nada a
# la fuente, y como control cruzado de la fecha que venga en la respuesta.
EPOCA_SNOWFLAKE = 1288834974657

# Por debajo de esto los ids son secuenciales y no llevan fecha. Son anteriores
# a noviembre de 2010, o sea afuera de cualquier ventana del corpus.
PRIMER_SNOWFLAKE = 1 << 41


class ErrorDeFuente(Exception):
    """La fuente no contestó lo que se le pidió. Lo traduce el que llama."""


class Usuario(NamedTuple):
    """Una cuenta uruguaya de esta ventana.

    `ubicacion` es el texto crudo del perfil y se guarda para poder auditar
    después por qué cayó en el departamento que cayó: la clasificación es
    heurística y va a haber que corregirla contra datos reales.
    """
    handle: str
    departamento: str
    ubicacion: str


class Tweet(NamedTuple):
    """El `id` sirve para no contarlo dos veces dentro de una corrida y **nunca
    se guarda**: en la base un mensaje es su texto y su fecha."""
    id: str
    texto: str
    fecha: datetime


class Cliente(Protocol):
    """De dónde salen los datos. Lo único que cambia entre implementaciones."""

    def poblacion(self, ventana: Ventana) -> dict[str, list[Usuario]]:
        """`{departamento: [usuarios]}` de esta ventana.

        Se calcula una vez por ventana y se cachea: reconstruirla en cada
        corrida costaría miles de pedidos, y peor, la población se movería
        entre una noche y la siguiente mientras se recolecta el mismo año.

        **Las cuentas semilla quedan afuera**: son el instrumento para
        encontrar gente, no parte del corpus. Una cuenta institucional publica
        comunicados, no conversa, y mete lenguaje de redacción en un corpus que
        quiere capturar cómo habla la gente.

        Puede tardar miles de pedidos, así que quien la implemente tiene que
        hacerla **reanudable**: si levanta `ScraperInterrumpido` a la mitad, lo
        ya resuelto no se puede perder.
        """

    def tweets(self, handles: list[str], dia: str) -> Iterable[Tweet]:
        """Lo que escribieron esas cuentas en ese día uruguayo, sin retweets.

        Recibe la lista entera y no una cuenta por vez porque la fuente acepta
        varias en la misma consulta; cuántas entran antes de que se corte es
        problema de quien implementa, no del adaptador.

        **Devuelve sólo tweets de ese día uruguayo.** No alcanza con pedirle el
        rango a la fuente: `since:`/`until:` trabajan sobre el día UTC y el
        nuestro empieza tres horas después, así que los bordes no coinciden.
        Quien implemente pide con margen y recorta con `dia_uy`; si no, tweets
        de un día caerían en el hilo del otro.

        **Incluye las respuestas que escribieron**, que son tweets como
        cualquier otro. No incluye las que recibieron: las de gente de afuera
        de la población no son parte del corpus, y las de adentro llegan por
        su propia cuenta.
        """

    def metricas(self) -> dict:
        """Opcional. Lo que esta fuente sume al resumen de la corrida."""


def fecha_de_id(tweet_id: str | int) -> datetime | None:
    """La fecha exacta que lleva adentro el id, en UTC y sin huso.

    `None` para los ids anteriores a noviembre de 2010, que son secuenciales y
    no la llevan. No se les inventa una: quedarían todos en la misma fecha y
    entrarían como copias.
    """
    try:
        n = int(tweet_id)
    except (TypeError, ValueError):
        return None
    if n < PRIMER_SNOWFLAKE:
        return None
    ms = (n >> 22) + EPOCA_SNOWFLAKE
    return datetime.fromtimestamp(ms / 1000, timezone.utc).replace(tzinfo=None)


def dia_uy(momento: datetime) -> str:
    """El día uruguayo de un timestamp UTC, como `2019-06-15`.

    Es el `external_id_t` del hilo. Va en día uruguayo y no UTC para que
    coincida con los bordes de la ventana, que `crud` arma sobre medianoche
    de acá: si no, el primero y el último día del año quedarían cortados.
    """
    return (momento - OFFSET_UY).date().isoformat()


# ── Quién es uruguayo y de dónde ─────────────────────────────────────────────

# Se decide en dos pasos a propósito. Primero si la cuenta es uruguaya, con
# señales que no se confunden con otro país; recién después, ya sabiendo que lo
# es, se resuelve el departamento con nombres que solos serían ambiguos.
# «Florida» sin más es Estados Unidos mucho más seguido que Uruguay, pero
# «Florida» en el perfil de alguien que ya sabemos uruguayo no lo es.

SIN_ESPECIFICAR = "Sin especificar"

_UY_EXPLICITO = re.compile(
    r"uruguay|uruguai|\buy\b|\brou\b|\U0001F1FA\U0001F1FE", re.IGNORECASE)

# Localidades que no se confunden con ningún otro lugar conocido. Alcanzan para
# decidir nacionalidad sin que el perfil diga «Uruguay».
_UY_INEQUIVOCO = (
    "montevideo", "mvd", "punta del este", "ciudad de la costa",
    "maldonado", "paysandu", "paysandú", "tacuarembo", "tacuarembó",
    "treinta y tres", "fray bentos", "piriapolis", "piriápolis",
    "punta carretas", "pocitos", "malvin", "malvín", "carrasco",
    "ciudad vieja", "las piedras", "atlantida", "atlántida",
    "colonia del sacramento", "canelones", "rivera", "artigas",
)

# Localidad -> departamento. Se consulta **después** de confirmar que es
# uruguaya, así que acá sí pueden entrar nombres ambiguos.
_LOCALIDADES: dict[str, str] = {}


def _cargar(depto: str, *localidades: str) -> None:
    _LOCALIDADES[depto.lower()] = depto
    for loc in localidades:
        _LOCALIDADES[loc] = depto


_cargar("Montevideo", "mvd", "mdeo", "ciudad vieja", "pocitos", "carrasco",
        "malvin", "malvín", "punta carretas", "cordon", "cordón", "buceo",
        "parque rodo", "parque rodó", "punta gorda", "sayago", "capital")
_cargar("Canelones", "ciudad de la costa", "las piedras", "pando", "atlantida",
        "atlántida", "solymar", "lagomar", "shangrila", "shangrilá",
        "parque del plata", "la paz", "progreso", "santa lucia", "santa lucía",
        "salinas", "el pinar", "costa de oro")
_cargar("Maldonado", "punta del este", "san carlos", "piriapolis", "piriápolis",
        "pan de azucar", "pan de azúcar", "la barra", "punta ballena")
_cargar("Colonia", "colonia del sacramento", "carmelo", "nueva helvecia",
        "juan lacaze", "rosario", "nueva palmira")
_cargar("San José", "san jose", "san josé", "san jose de mayo", "libertad",
        "ciudad del plata")
_cargar("Rocha", "la paloma", "chuy", "castillos", "cabo polonio",
        "punta del diablo", "la pedrera")
_cargar("Paysandú", "paysandu", "guichon", "guichón")
_cargar("Salto", "salto grande", "termas")
_cargar("Rivera", "tranqueras", "minas de corrales")
_cargar("Artigas", "bella union", "bella unión")
_cargar("Tacuarembó", "tacuarembo", "paso de los toros")
_cargar("Cerro Largo", "melo", "rio branco", "río branco")
_cargar("Treinta y Tres", "vergara", "santa clara de olimar")
_cargar("Durazno", "sarandi del yi", "sarandí del yí")
_cargar("Flores", "trinidad")
_cargar("Florida", "sarandi grande", "sarandí grande")
_cargar("Lavalleja", "minas", "jose pedro varela", "josé pedro varela")
_cargar("Río Negro", "rio negro", "fray bentos", "young")
_cargar("Soriano", "mercedes", "dolores", "cardona")

# El nombre más largo primero: «san jose de mayo» tiene que ganarle a «san jose»,
# y «rio negro» a «rocha» dentro de la misma cadena.
_ORDEN = sorted(_LOCALIDADES, key=len, reverse=True)


def es_uruguayo(ubicacion: str) -> bool:
    """Si el perfil declara Uruguay, de forma explícita o por una localidad que
    no se confunde con ningún otro lugar.

    Es deliberadamente conservador: perder un uruguayo cuesta un poco de corpus,
    meter un extranjero ensucia el corpus de todos los años.
    """
    texto = (ubicacion or "").strip().lower()
    if not texto:
        return False
    if _UY_EXPLICITO.search(texto):
        return True
    return any(loc in texto for loc in _UY_INEQUIVOCO)


def departamento_de(ubicacion: str) -> str:
    """El departamento que declara el perfil, o `Sin especificar`.

    **Se llama sólo sobre cuentas que ya pasaron `es_uruguayo`.** Quien puso
    nada más que «Uruguay» cae en `Sin especificar`, que probablemente termine
    siendo el grupo más grande; eso hay que medirlo y está anotado como riesgo.

    La tabla es heurística y se va a corregir contra datos reales: para eso
    `Usuario` conserva el texto crudo.
    """
    texto = (ubicacion or "").strip().lower()
    for loc in _ORDEN:
        if loc in texto:
            return _LOCALIDADES[loc]
    return SIN_ESPECIFICAR


# ── Las consultas ────────────────────────────────────────────────────────────

# Tope conservador para el largo de una consulta. **No está verificado contra
# X**: si el real fuera más chico, la consulta se cortaría y devolvería de
# menos sin avisar, que es la peor forma de fallar. Quedarse corto sólo cuesta
# hacer más consultas, así que se elige errar para ese lado.
MAX_CONSULTA = 480

# Un día de margen a cada lado, porque `since:`/`until:` van por día UTC y el
# nuestro arranca tres horas después. Lo que sobra lo recorta el cliente con
# `dia_uy`; sin el margen se perderían las primeras tres horas del día.
MARGEN = timedelta(days=1)


def _rango(dia: str) -> tuple[str, str]:
    """`(since, until)` con margen, a partir de un día uruguayo."""
    d = datetime.fromisoformat(dia)
    return ((d - MARGEN).date().isoformat(), (d + MARGEN).date().isoformat())


def consultas_del_dia(handles: list[str], dia: str) -> Iterable[str]:
    """Las consultas que cubren a esas cuentas en ese día.

    Se agrupan de a varias con `OR` porque una consulta por cuenta multiplicaría
    los pedidos por el tamaño de la población. Se parten cuando la consulta se
    pasa del tope.

    El `-filter:retweets` es **una optimización, no la garantía**. Está probado
    que X lo reconoce —si no, devolvería vacío, como pasa con los operadores que
    no existen— pero que devuelva resultados no demuestra que esté excluyendo
    algo. La garantía la da el cliente descartando al parsear: así, si el
    operador alguna vez deja de aplicarse, se pierde ancho de banda y no la
    limpieza del corpus.
    """
    if not handles:
        return
    since, until = _rango(dia)
    cola = f") since:{since} until:{until} -filter:retweets"

    grupo: list[str] = []
    largo = 0
    for handle in handles:
        pieza = f"from:{handle}"
        # +4 por el " OR " que lo une al anterior.
        extra = len(pieza) + (4 if grupo else 1)
        if grupo and largo + extra + len(cola) > MAX_CONSULTA:
            yield "(" + " OR ".join(grupo) + cola
            grupo, largo = [], 0
            extra = len(pieza) + 1
        grupo.append(pieza)
        largo += extra
    if grupo:
        yield "(" + " OR ".join(grupo) + cola


def consulta_de_semilla(semilla: str, ventana: Ventana) -> str:
    """Quién le habló a una semilla dentro de la ventana.

    De acá salen los candidatos a entrar en la población. Se piden las
    respuestas y no las menciones sueltas porque una mención puede ser una
    cadena de retweets ajena; una respuesta es alguien hablándole.
    """
    inicio, fin = ventana
    desde = (inicio - MARGEN).date().isoformat()
    hasta = (fin + MARGEN).date().isoformat()
    return f"to:{semilla} since:{desde} until:{hasta} -filter:retweets"


def recomponer(texto: str) -> str:
    """Rearma pares sustitutos UTF-16 sueltos, como en GameOver y Militaria.

    Acá pesa más que en los foros: los tweets son emoji puro, y uno solo mal
    formado corta a pymysql dentro de `guardar` y cierra el job en ERROR.
    """
    if not any("\ud800" <= c <= "\udfff" for c in texto):
        return texto
    try:
        return texto.encode("utf-16", "surrogatepass").decode("utf-16")
    except UnicodeDecodeError:
        return "".join(c for c in texto if not ("\ud800" <= c <= "\udfff"))
