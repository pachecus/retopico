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
from .cliente_sesion import (RUTA_SESION, ClienteSesion, SesionVencida,
                             _sesion, aguardar_cuota)

BUSQUEDA = "https://x.com/search"

# El margen de un día a cada lado: `since:`/`until:` van por día UTC y el
# uruguayo arranca tres horas después.
UN_DIA = timedelta(days=1)

# Cuánto esperar a que la página pida la primera tanda, y entre scroll y scroll.
# El segundo es la pausa de cortesía: cada scroll dispara un pedido.
ESPERA_INICIAL_MS = 6_000
PAUSA_SCROLL_MS = 2_500

# Cuántos scrolls sin nada nuevo antes de dejar de scrollear.  Dos y no uno
# porque X a veces devuelve una tanda vacía y sigue teniendo.
SECOS = 2

# Tope de scrolls por consulta. X corta la búsqueda a cierta profundidad y deja
# de dar sin avisar; llegar acá no significa que no haya más, y por eso existe
# el caminado por `max_id`.
MAX_SCROLLS = 25

# Tope de consultas encadenadas para un mismo tramo. Es una guarda contra un
# caminado que no avanza, no un límite de recolección.
MAX_PASOS = 60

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
        self._consultas = 0
        self._scrolls = 0
        self._respuestas = 0
        self._incompletos = 0
        self._esperas = 0

    def metricas(self) -> dict:
        return {
            "consultas_de_catalogo": self._consultas,
            "scrolls": self._scrolls,
            "respuestas_de_busqueda": self._respuestas,
            "tramos_incompletos": self._incompletos,
            "esperas_de_cuota": self._esperas,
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
        try:
            if self._navegador is not None:
                self._navegador.close()
        except Exception as e:
            self._log.warning("cierre_sucio", que="navegador", error=str(e))
        try:
            if self._pw is not None:
                self._pw.stop()
        except Exception as e:
            self._log.warning("cierre_sucio", que="playwright", error=str(e))
        self._pw = self._navegador = self._ctx = None

    # ── La interfaz ──────────────────────────────────────────────────────────

    def publicaciones(self, handle: str, ventana: Ventana) -> Iterator[Publicacion]:
        """Los tweets de la cuenta dentro de la ventana, del más nuevo al más viejo.

        **Se camina hacia atrás por identificador.** X corta cada búsqueda a
        cierta profundidad y deja de dar sin avisar: pidiendo cuatro días de una
        cuenta grande devolvió sólo los últimos tres, y ni partiendo el rango en
        días sueltos daba más. Lo que sí funciona es volver a preguntar lo mismo
        con `max_id` apuntando al más viejo que vino, que trae los anteriores.

        Medido: la primera consulta dio 320 publicaciones desde el 27 a las
        20:56; la segunda, con `max_id`, trajo 140 más y llegó hasta el 26 a las
        10:13.

        A la consulta se le da **un día de margen a cada lado**, porque
        `since:`/`until:` van por día UTC y el nuestro arranca tres horas
        después. Lo que sobra lo descarta el filtro de la ventana.
        """
        inicio, fin = ventana
        consulta = (f"from:{handle} "
                    f"since:{(inicio - UN_DIA).date().isoformat()} "
                    f"until:{(fin + UN_DIA).date().isoformat()} "
                    f"-filter:retweets")

        vistos: set[str] = set()
        corte: str | None = None

        for paso in range(MAX_PASOS):
            lote = self._buscar(consulta if corte is None
                                else f"{consulta} max_id:{corte}")
            nuevos = [p for p in lote if p.id not in vistos]
            if not nuevos:
                # Ni el primer paso trajo nada, o el caminado dejó de avanzar.
                # En los dos casos se terminó: seguir pidiendo lo mismo no va a
                # cambiar la respuesta.
                return

            for pub in nuevos:
                vistos.add(pub.id)
                if inicio <= pub.fecha < fin:
                    yield pub

            mas_viejo = min(lote, key=lambda p: p.fecha)
            if mas_viejo.fecha <= inicio:
                # Se llegó más atrás de lo que se pedía: el tramo está cubierto.
                return
            corte = mas_viejo.id

            if self._corrida is not None and self._corrida.vencido():
                return
        else:
            # Se acabaron los pasos con la cuenta todavía dando: el tramo quedó
            # corto y hay que decirlo, porque el hilo se va a marcar igual.
            self._incompletos += 1
            self._log.warning("catalogo_incompleto", cuenta=handle,
                              pasos=MAX_PASOS)

    def _buscar(self, consulta: str) -> list[Publicacion]:
        """Una consulta, scrolleada hasta que deje de traer."""
        ctx = self._abrir()
        pagina = ctx.new_page()
        recogidos: dict[str, Publicacion] = {}
        estados: list[int] = []
        resets: list[float] = []
        self._consultas += 1

        def al_responder(resp):
            if "SearchTimeline" not in resp.url:
                return
            self._respuestas += 1
            estados.append(resp.status)
            try:
                resets.append(float(resp.headers.get("x-rate-limit-reset")))
            except (TypeError, ValueError):
                pass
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

        # **Una consulta vacía no siempre está vacía.** Si X cortó por límite de
        # uso, la página se ve igual de normal y devuelve cero: sin mirar el
        # código de la respuesta eso pasaría por «esta cuenta no publicó nada» y
        # el tramo quedaría dado por cubierto para siempre.
        if not recogidos:
            if 429 in estados:
                # La cuota de la búsqueda es aparte y más chica: 50 cada quince
                # minutos. Se espera el reset igual que en la vía HTTP, y quien
                # llama reintenta el mismo tramo.
                if resets:
                    self._esperas += 1
                    aguardar_cuota(self._log, self._corrida, "SearchTimeline",
                                   max(resets), 0)
                    return self._buscar(consulta)
                raise base.CuotaAgotada("X cortó la búsqueda por límite de uso")
            malos = [e for e in estados if e != 200]
            if malos:
                raise ErrorDeFuente(
                    f"la búsqueda contestó {malos} y no trajo nada: {consulta!r}")
            if not estados:
                raise ErrorDeFuente(
                    f"la página no llegó a pedir la búsqueda: {consulta!r}")

        return sorted(recogidos.values(), key=lambda p: p.fecha)

    # ── Parseo ───────────────────────────────────────────────────────────────

    @staticmethod
    def _leer(cuerpo: dict) -> Iterator[Publicacion]:
        from .cliente_sesion import _utc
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
