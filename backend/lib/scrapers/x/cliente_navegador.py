"""
El catálogo de una cuenta, con un navegador de verdad.

Es la única parte que no se puede hacer con HTTP: X protege la búsqueda con un
token que calcula su propio JavaScript y con cookies de Cloudflare. En vez de
reimplementar eso —que sería evadir un control puesto a propósito— se abre un
Chromium, se le ponen las cookies de la sesión, **se navega la búsqueda como
una persona** y se escuchan las respuestas de red que la propia página pide.

No se raspa el DOM: lo que se lee es el mismo JSON que devuelve la API, con el
texto sin truncar y la fecha exacta. Los selectores de X cambian seguido; la
forma de su respuesta, mucho menos.

Playwright se importa adentro de la clase a propósito: el módulo tiene que poder
importarse en un contenedor que todavía no lo tenga instalado.
"""

import urllib.parse
from datetime import timedelta
from pathlib import Path
from typing import Iterator

from .. import base
from .cliente import ErrorDeFuente, Publicacion, Ventana
from .cliente_sesion import RUTA_SESION, ClienteSesion, SesionVencida, _sesion, _utc

BUSQUEDA = "https://x.com/search"

# El margen de un dia a cada lado: `since:`/`until:` van por dia UTC y el
# uruguayo arranca tres horas despues.
UN_DIA = timedelta(days=1)

# Cuánto esperar a que la página pida la primera tanda, y entre scroll y scroll.
# El segundo es la pausa de cortesía: cada scroll dispara un pedido.
ESPERA_INICIAL_MS = 6_000
PAUSA_SCROLL_MS = 2_500

# Cuántos scrolls sin tweets nuevos antes de dejar de scrollear. Dos y no uno
# porque X a veces devuelve una tanda vacía y sigue teniendo.
#
# **Que deje de traer NO significa que el tramo esté cubierto.** X corta la
# búsqueda a cierta profundidad y devuelve sólo lo más reciente del rango: se
# midió pedir octubre entero de una cuenta grande y recibir sólo los últimos
# cuatro días. Quién decide si el tramo está cubierto es `_cubierto`.
SECOS = 2

# Tope de scrolls por día. Es una guarda contra un día que no termina nunca, no
# un límite de recolección: un día de una cuenta no da para tanto.
MAX_SCROLLS = 40

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36")

# Lo que pone Cloudflare cuando decide que no somos un navegador.
MUROS = ("Just a moment", "Verifying you are human", "cf-browser-verification")


def _cubierto(publicaciones: list[Publicacion], desde) -> bool:
    """Si lo que vino cubre el tramo desde su principio.

    La señal es el **más viejo** que devolvió la búsqueda. Si se pidió desde el
    1 y lo más viejo es del 27, X cortó por profundidad y falta todo el medio:
    ese tramo hay que partirlo.

    La prueba es **estricta**: el más viejo tiene que caer en el margen, o sea
    antes del inicio del tramo. Recién ahí se sabe que la búsqueda llegó más
    atrás de lo que se le pedía y que nada quedó cortado por delante. Con una
    tolerancia de un día se colaba medio día de tweets faltantes sin que nada
    lo notara —medido: El País el día de la elección, con las primeras 18 horas
    ausentes y el tramo dándose por cubierto—.

    Un tramo sin nada se da por cubierto: no hay nada que partir, y así los
    períodos en que la cuenta no publicó terminan enseguida en vez de bisectarse
    hasta el día. Que «vacío» sea de verdad vacío y no un error lo garantiza
    quien llama, mirando el código de las respuestas.

    Se equivoca hacia partir de más: una cuenta que de verdad no publicó en el
    margen va a gastar consultas para confirmarlo, y la bisección corta en el
    día. Gastar pedidos es barato; perder mensajes en silencio no.
    """
    if not publicaciones:
        return True
    return publicaciones[0].fecha <= desde


def _meses(inicio, fin) -> list[tuple]:
    """La ventana partida en tramos de a un mes, que es por donde se empieza.

    Un mes y no el año entero porque un tramo demasiado grande se parte igual,
    y cada partición cuesta una búsqueda tirada.
    """
    tramos, desde = [], inicio
    while desde < fin:
        siguiente = desde + timedelta(days=30)
        tramos.append((desde, min(siguiente, fin)))
        desde = siguiente
    return tramos


class ClienteNavegador:
    """Un Chromium con la sesión puesta, que enumera catálogos."""

    def __init__(self, log, corrida: base.Corrida | None = None,
                 ruta: Path = RUTA_SESION, headless: bool = True):
        self._log = log
        self._corrida = corrida
        self._auth, self._ct0 = _sesion(ruta)
        self._headless = headless
        self._pw = None
        self._navegador = None
        self._ctx = None
        self._tramos = 0
        self._partidos = 0
        self._desbordados = 0
        self._scrolls = 0
        self._respuestas = 0

    def metricas(self) -> dict:
        return {
            "tramos_buscados": self._tramos,
            "tramos_partidos": self._partidos,
            "tramos_desbordados": self._desbordados,
            "scrolls": self._scrolls,
            "respuestas_de_busqueda": self._respuestas,
        }

    # ── Ciclo de vida ────────────────────────────────────────────────────────

    def _abrir(self):
        """Arranca el navegador la primera vez que se lo necesita.

        Se reusa para toda la corrida: levantar Chromium cuesta segundos, y
        hacerlo por cuenta sería tirar minutos por foro.
        """
        if self._ctx is not None:
            return self._ctx
        try:
            from playwright.sync_api import sync_playwright
        except ImportError:
            raise base.ScraperInterrumpido(
                "falta Playwright en la imagen: el catálogo de X lo necesita. "
                "Ver el README del módulo") from None

        self._pw = sync_playwright().start()
        self._navegador = self._pw.chromium.launch(headless=self._headless)
        self._ctx = self._navegador.new_context(
            user_agent=UA, locale="es-UY", viewport={"width": 1280, "height": 900})
        self._ctx.add_cookies([
            {"name": "auth_token", "value": self._auth, "domain": ".x.com", "path": "/"},
            {"name": "ct0", "value": self._ct0, "domain": ".x.com", "path": "/"},
        ])
        return self._ctx

    def cerrar(self) -> None:
        """Se llama pase lo que pase: un Chromium que queda vivo se come la
        memoria del contenedor hasta que alguien lo note."""
        for obj, nombre in ((self._navegador, "navegador"), (self._pw, "playwright")):
            if obj is None:
                continue
            try:
                obj.close() if nombre == "navegador" else obj.stop()
            except Exception as e:
                self._log.warning("cierre_sucio", que=nombre, error=str(e))
        self._pw = self._navegador = self._ctx = None

    # ── La interfaz ──────────────────────────────────────────────────────────

    def publicaciones(self, handle: str, ventana: Ventana) -> Iterator[Publicacion]:
        """Los tweets de la cuenta dentro de la ventana.

        **El tramo se adapta al volumen de la cuenta.** Se arranca pidiendo un
        mes entero; si la búsqueda se agota sola, ese mes costó un puñado de
        pedidos y se terminó. Si en cambio llegó al tope de scrolls —o sea que
        había más de lo que X muestra de una vez— el tramo se parte al medio y
        se reintenta cada mitad.

        Sin esto el costo lo fijaría la cuenta más pesada del conjunto: una
        intendencia que publica tres cosas por día gastaría 365 pedidos al año
        para traer lo que entra en diez. Con esto, cada cuenta paga lo suyo.

        A cada consulta se le da **un día de margen a cada lado**, porque
        `since:`/`until:` van por día UTC y el nuestro arranca tres horas
        después. Los tramos vecinos se pisan, y por eso la deduplicación por id
        no es opcional: sin ella el mismo tweet entraría dos veces al catálogo y
        el segundo chocaría contra el índice único de `thread`.
        """
        inicio, fin = ventana
        vistos: set[str] = set()
        # Pila, para emitir en orden cronológico: se apila al revés y se saca
        # del final.
        pendientes = list(reversed(_meses(inicio, fin)))

        while pendientes:
            desde, hasta = pendientes.pop()
            publicaciones, completo = self._buscar(handle, desde, hasta)
            self._tramos += 1

            for pub in publicaciones:
                if pub.id in vistos:
                    continue
                vistos.add(pub.id)
                if inicio <= pub.fecha < fin:
                    yield pub

            if not completo:
                if hasta - desde > UN_DIA:
                    medio = desde + (hasta - desde) / 2
                    self._partidos += 1
                    pendientes.append((medio, hasta))
                    pendientes.append((desde, medio))
                else:
                    # Un solo día que desborda: X no muestra más que esto, así
                    # que partir de nuevo no traería nada. Se anota, porque es
                    # la única forma de saber que ese día quedó corto.
                    self._desbordados += 1
                    self._log.warning("dia_desbordado", cuenta=handle,
                                      dia=desde.date().isoformat())

            if self._corrida is not None and self._corrida.vencido():
                return

    def _buscar(self, handle: str, desde, hasta) -> tuple[list[Publicacion], bool]:
        """`(publicaciones, completo)` de un tramo.

        `completo=False` significa que el tramo **no quedó cubierto** y hay que
        partirlo. No alcanza con mirar si la búsqueda dejó de traer: X corta a
        cierta profundidad y deja de dar sin avisar que hay más.
        """
        consulta = (f"from:{handle} "
                    f"since:{(desde - UN_DIA).date().isoformat()} "
                    f"until:{(hasta + UN_DIA).date().isoformat()} "
                    f"-filter:retweets")

        ctx = self._abrir()
        pagina = ctx.new_page()
        recogidos: dict[str, Publicacion] = {}
        estados: list[int] = []

        def al_responder(resp):
            if "SearchTimeline" not in resp.url:
                return
            self._respuestas += 1
            estados.append(resp.status)
            try:
                cuerpo = resp.json()
            except Exception:
                return
            for pub in self._leer(cuerpo):
                recogidos.setdefault(pub.id, pub)

        pagina.on("response", al_responder)
        try:
            url = f"{BUSQUEDA}?q={urllib.parse.quote(consulta)}&f=live"
            pagina.goto(url, wait_until="domcontentloaded", timeout=45_000)
            pagina.wait_for_timeout(ESPERA_INICIAL_MS)

            contenido = pagina.content()
            for muro in MUROS:
                if muro in contenido:
                    raise SesionVencida(
                        f"Cloudflare interpuso un desafío ({muro!r}): el "
                        f"navegador headless dejó de alcanzar")
            if "/login" in pagina.url or "/i/flow" in pagina.url:
                raise SesionVencida("X mandó al login: las cookies ya no sirven")

            secos = 0
            for _ in range(MAX_SCROLLS):
                antes = len(recogidos)
                pagina.mouse.wheel(0, 3000)
                pagina.wait_for_timeout(PAUSA_SCROLL_MS)
                self._scrolls += 1
                secos = 0 if len(recogidos) > antes else secos + 1
                if secos >= SECOS:
                    break
                if self._corrida is not None and self._corrida.vencido():
                    break
        except SesionVencida:
            raise
        except Exception as e:
            raise ErrorDeFuente(
                f"{type(e).__name__} buscando {consulta!r}") from None
        finally:
            try:
                pagina.close()
            except Exception:
                pass

        # **Un tramo vacío no siempre está vacío.** Si X cortó por límite de
        # uso, la página se ve igual de normal y la búsqueda devuelve cero: sin
        # mirar el código de la respuesta, eso pasaría por «esta cuenta no
        # publicó nada» y el hilo quedaría marcado como cubierto para siempre.
        if not recogidos:
            if 429 in estados:
                raise base.CuotaAgotada("X cortó la búsqueda por límite de uso")
            malos = [e for e in estados if e != 200]
            if malos:
                raise ErrorDeFuente(
                    f"la búsqueda contestó {malos} y no trajo nada: {consulta!r}")
            if not estados:
                raise ErrorDeFuente(
                    f"la página no llegó a pedir la búsqueda: {consulta!r}")

        publicaciones = sorted(recogidos.values(), key=lambda p: p.fecha)
        return publicaciones, _cubierto(publicaciones, desde)

    # ── Parseo ───────────────────────────────────────────────────────────────

    @staticmethod
    def _leer(cuerpo: dict) -> Iterator[Publicacion]:
        raiz = (((cuerpo.get("data") or {}).get("search_by_raw_query") or {})
                .get("search_timeline") or {}).get("timeline") or {}
        for instruccion in raiz.get("instructions") or []:
            for entrada in instruccion.get("entries") or []:
                if not (entrada.get("entryId") or "").startswith("tweet-"):
                    continue
                res = (((entrada.get("content") or {}).get("itemContent") or {})
                       .get("tweet_results") or {}).get("result") or {}
                if res.get("__typename") == "TweetWithVisibilityResults":
                    res = res.get("tweet") or {}
                legacy = res.get("legacy") or {}
                ident = res.get("rest_id") or legacy.get("id_str")
                fecha = _utc(legacy.get("created_at"))
                if not ident or fecha is None:
                    continue
                # Un retweet no es publicación de la cuenta: es texto ajeno, y
                # sus respuestas cuelgan del original y no de acá.
                if legacy.get("retweeted_status_result") or \
                        (legacy.get("full_text") or "").startswith("RT @"):
                    continue
                nota = (((res.get("note_tweet") or {}).get("note_tweet_results") or {})
                        .get("result") or {}).get("text")
                yield Publicacion(
                    id=str(ident),
                    texto=nota or legacy.get("full_text") or "",
                    fecha=fecha,
                    respuestas=int(legacy.get("reply_count") or 0),
                )


class ClienteX:
    """Compone los dos: navegador para el catálogo, HTTP para el resto.

    El navegador es lo caro y lo frágil, así que se lo usa sólo donde no hay
    alternativa. Resolver una cuenta y traer respuestas andan por HTTP, con el
    triple de cuota y sin levantar un Chromium.
    """

    def __init__(self, log, corrida: base.Corrida | None = None,
                 headless: bool = True):
        self._http = ClienteSesion(log, corrida)
        self._nav = ClienteNavegador(log, corrida, headless=headless)

    def cuenta(self, handle: str) -> str | None:
        return self._http.cuenta(handle)

    def publicaciones(self, handle: str, ventana: Ventana) -> Iterator[Publicacion]:
        return self._nav.publicaciones(handle, ventana)

    def respuestas(self, tweet_id: str):
        return self._http.respuestas(tweet_id)

    def metricas(self) -> dict:
        return {**self._http.metricas(), **self._nav.metricas()}

    def cerrar(self) -> None:
        self._nav.cerrar()
