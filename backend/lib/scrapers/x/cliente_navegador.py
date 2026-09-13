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

# Cuántos scrolls sin tweets nuevos antes de dar el día por agotado. Dos y no
# uno porque X a veces devuelve una tanda vacía y sigue teniendo.
SECOS = 2

# Tope de scrolls por día. Es una guarda contra un día que no termina nunca, no
# un límite de recolección: un día de una cuenta no da para tanto.
MAX_SCROLLS = 40

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36")

# Lo que pone Cloudflare cuando decide que no somos un navegador.
MUROS = ("Just a moment", "Verifying you are human", "cf-browser-verification")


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
        self._dias = 0
        self._scrolls = 0
        self._respuestas = 0

    def metricas(self) -> dict:
        return {
            "dias_buscados": self._dias,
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
        """Los tweets de la cuenta dentro de la ventana, día por día.

        Se va por día y no por el año entero porque cada día es un punto natural
        donde cortar: si vence la franja a mitad de un año, lo recorrido hasta
        ahí ya fue emitido y guardado.

        El rango que se le pide a X lleva **un día de margen a cada lado**,
        porque `since:`/`until:` trabajan sobre el día UTC y el nuestro arranca
        tres horas después. Lo que sobra lo descarta el filtro de la ventana.
        """
        inicio, fin = ventana
        vistos: set[str] = set()
        dia = inicio

        while dia < fin:
            desde = (dia - UN_DIA).date().isoformat()
            hasta = (dia + UN_DIA * 2).date().isoformat()
            consulta = f"from:{handle} since:{desde} until:{hasta} -filter:retweets"

            for pub in self._un_dia(consulta):
                if pub.id in vistos:
                    # El margen hace que días vecinos se pisen: sin esto el
                    # mismo tweet entraría dos veces al catálogo y el segundo
                    # chocaría contra el índice único de `thread`.
                    continue
                vistos.add(pub.id)
                if inicio <= pub.fecha < fin:
                    yield pub

            self._dias += 1
            dia += UN_DIA
            if self._corrida is not None and self._corrida.vencido():
                return

    def _un_dia(self, consulta: str) -> list[Publicacion]:
        """Navega una búsqueda y scrollea hasta que deje de traer cosas."""
        ctx = self._abrir()
        pagina = ctx.new_page()
        recogidos: dict[str, Publicacion] = {}

        def al_responder(resp):
            if "SearchTimeline" not in resp.url:
                return
            self._respuestas += 1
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
                        f"Cloudflare interpuso un desafío ({muro!r}): el navegador "
                        f"headless dejó de alcanzar")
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
            raise ErrorDeFuente(f"{type(e).__name__} buscando {consulta!r}") from None
        finally:
            try:
                pagina.close()
            except Exception:
                pass

        return sorted(recogidos.values(), key=lambda p: p.fecha)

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
