"""
Cliente de X sobre la sesión guardada: HTTP, cuota y parseo de la respuesta.

Habla con la misma API interna que usa el sitio, con las cookies de una sesión
iniciada a mano. No abre un navegador: `adaptador.py` no sabe nada de esto.

**Dos de las tres cosas que hacen falta andan por acá.** Resolver una cuenta y
traer las respuestas a un tweet funcionan con HTTP común, verificado contra la
cuenta del proyecto. Enumerar lo que una cuenta publicó en una ventana lejana
**no**: eso pide búsqueda, y X la protege con un token que calcula su propio
JavaScript y con cookies de Cloudflare. Ver `publicaciones()`.
"""

import json
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Iterator

from .. import base
from .cliente import ErrorDeFuente, Publicacion, Respuesta, Ventana

RUTA_SESION = Path(__file__).resolve().parent / "x_session.json"

GRAPHQL = "https://x.com/i/api/graphql"

# El bearer público del cliente web. No es un secreto: viaja en el bundle que
# sirve `abs.twimg.com`, igual para todo el mundo. Si deja de andar, se saca de
# ahí buscando la cadena que empieza con `AAAAAAAA`.
BEARER = ("AAAAAAAAAAAAAAAAAAAAANRILgAAAAAAnNwIzUejRCOuH5E6I8xnZz4puTs%3D"
          "1Zv7ttfk8LF81IUq16cHjhLTvJu4FA33AGWWjCpTnA")

# Los identificadores de cada operación viven en el mismo bundle y **X los
# cambia cada tanto**. Cuando eso pase, todo esto empieza a dar 404 vacío: se
# reemplazan buscando `operationName:"TweetDetail"` en ese archivo.
OPS = {
    "UserByScreenName": "KybxDj9RrADIITXlGG8kpw",
    "TweetDetail": "FyR-GrebyjdkRoW1z6uCgQ",
}

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36")

PAUSA_SEGUNDOS = 1.5
TIMEOUT_SEGUNDOS = 45
REINTENTOS = 3
TRANSITORIOS = (500, 502, 503, 504)

# Cuántos pedidos dejar sin usar antes de parar. Apurar el último margen es lo
# que hace que la cuenta arranque la corrida siguiente sin nada.
RESERVA = 5

# La cuota de X se repone sola cada quince minutos, y la respuesta dice en qué
# segundo exacto. Cuando se agota **no hay que abandonar la corrida**: si el
# reset cae dentro de la franja, conviene esperarlo y seguir.
#
# Medido: la primera corrida real gastó los 150 pedidos en seis minutos y cerró,
# dejando sin usar el 88% de la franja. Con la espera, una franja de dos horas
# entra en ocho ventanas de cuota en vez de una.
ESPERA_MAX_SEGUNDOS = 16 * 60

# Unos segundos de más, porque el reloj de X y el nuestro no son el mismo.
MARGEN_RESET = 5


class SesionVencida(base.ScraperInterrumpido):
    """Las cookies dejaron de servir. **No es un error de programa**: alguien
    tiene que volver a iniciar sesión a mano y guardar el archivo.

    Sale como INTERRUPTED y no como ERROR a propósito, pero el log tiene que
    gritarlo: si fallara callado, el job seguiría cerrando «bien» todas las
    mañanas sin traer un solo mensaje.
    """


def _sesion(ruta: Path) -> tuple[str, str]:
    """Las dos cookies del archivo. Lanza claro si falta o está sin llenar."""
    if not ruta.exists():
        raise SesionVencida(
            f"no existe {ruta.name}: hay que iniciar sesión y guardar las cookies")
    try:
        d = json.loads(ruta.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        raise SesionVencida(f"{ruta.name} ilegible: {e}") from None

    auth, ct0 = (d.get("auth_token") or ""), (d.get("ct0") or "")
    if not auth or not ct0 or "PEGA" in auth or "PEGA" in ct0:
        raise SesionVencida(f"{ruta.name} todavía tiene los marcadores, no las cookies")
    return auth, ct0


def _utc(cuando: str) -> datetime | None:
    """La fecha de X —`Sat Sep 12 21:34:01 +0000 2026`— a UTC sin huso, que es
    la convención de `date_m` para las cinco redes."""
    try:
        d = datetime.strptime(cuando, "%a %b %d %H:%M:%S %z %Y")
    except (TypeError, ValueError):
        return None
    return d.astimezone(timezone.utc).replace(tzinfo=None)


def aguardar_cuota(log, corrida, op: str, reset: float, restantes: int) -> None:
    """Duerme hasta que X reponga la cuota, o corta si no da el tiempo.

    Esperar y no abandonar es lo que hace que una franja rinda: la cuota se
    repone cada quince minutos, así que una franja de dos horas entra en ocho
    ventanas. Se corta sólo cuando el reset cae **después** del plazo, porque
    ahí esperar sería dormir hasta que el orquestador nos mate igual.

    La usan las dos vías —la HTTP y la del navegador— porque las dos tienen su
    propia cuota y las dos chocan.
    """
    espera = reset - time.time() + MARGEN_RESET
    if espera <= 0:
        # Ya se repuso y el contador de la respuesta venía viejo.
        return
    if espera > ESPERA_MAX_SEGUNDOS:
        raise base.CuotaAgotada(
            f"{op} pide esperar {espera / 60:.0f} min, más de lo que dura una "
            f"ventana: algo no cierra")

    plazo = corrida.plazo if corrida is not None else None
    if plazo is not None and datetime.now() + timedelta(seconds=espera) >= plazo:
        raise base.CuotaAgotada(
            f"se agotó {op} y el reset cae después de la franja "
            f"({espera / 60:.1f} min)")

    log.info("esperando_cuota", operacion=op, segundos=round(espera),
             restantes=restantes)
    time.sleep(espera)


class ClienteSesion:
    """Una sesión contra la API interna, con pausa de cortesía y cuota."""

    def __init__(self, log, corrida: base.Corrida | None = None,
                 ruta: Path = RUTA_SESION, pausa: float = PAUSA_SEGUNDOS):
        self._log = log
        self._corrida = corrida
        self._auth, self._ct0 = _sesion(ruta)
        self._pausa = pausa
        self._ultimo = 0.0
        self._pedidos = 0
        self._retweets = 0
        self._largos = 0
        self._esperas = 0
        self._segundos_esperando = 0.0
        # Por operacion: X lleva un contador separado para cada una, y esperar
        # el reset de una porque se agoto la otra seria tirar minutos.
        self._cuota: dict[str, tuple[int, float]] = {}

    def metricas(self) -> dict:
        return {
            "requests": self._pedidos,
            "retweets_descartados": self._retweets,
            "respuestas_largas": self._largos,
            "esperas_de_cuota": self._esperas,
            "segundos_esperando_cuota": round(self._segundos_esperando),
            "cuota_restante": {k: v[0] for k, v in self._cuota.items()},
        }

    # ── Transporte ───────────────────────────────────────────────────────────

    def _esperar(self) -> None:
        resto = self._pausa - (time.monotonic() - self._ultimo)
        if resto > 0:
            time.sleep(resto)

    def _cabeceras(self) -> dict:
        return {
            "User-Agent": UA,
            "Accept": "*/*",
            "Accept-Language": "es-UY,es;q=0.9",
            "Authorization": f"Bearer {BEARER}",
            "Content-Type": "application/json",
            "Referer": "https://x.com/",
            "Cookie": f"auth_token={self._auth}; ct0={self._ct0}",
            "x-csrf-token": self._ct0,
            "x-twitter-active-user": "yes",
            "x-twitter-auth-type": "OAuth2Session",
            "x-twitter-client-language": "es",
        }

    def _pedir(self, op: str, variables: dict, features: dict | None = None) -> dict:
        """Una llamada a GraphQL. Devuelve el `data` ya parseado.

        El 404 con cuerpo vacío es la forma en que X rechaza sin explicar: pasa
        cuando el identificador de la operación quedó viejo, o cuando la
        operación exige el token que sólo genera un navegador. Se traduce a un
        mensaje que diga eso, porque el código HTTP solo despista.
        """
        url = (f"{GRAPHQL}/{OPS[op]}/{op}?"
               + urllib.parse.urlencode({
                   "variables": json.dumps(variables, separators=(",", ":")),
                   "features": json.dumps(features or {}, separators=(",", ":")),
               }))

        for intento in range(REINTENTOS):
            self._esperar()
            pedido = urllib.request.Request(url, headers=self._cabeceras())
            try:
                with urllib.request.urlopen(pedido, timeout=TIMEOUT_SEGUNDOS) as r:
                    cuerpo, estado, cabeceras = r.read(), r.status, r.headers
            except urllib.error.HTTPError as e:
                cuerpo, estado, cabeceras = e.read(), e.code, e.headers
            except (urllib.error.URLError, TimeoutError) as e:
                if intento == REINTENTOS - 1:
                    raise ErrorDeFuente(f"{type(e).__name__} en {op}") from None
                time.sleep(self._pausa * (intento + 2))
                continue
            finally:
                self._ultimo = time.monotonic()
                self._pedidos += 1

            self._anotar_cuota(op, cabeceras)

            if estado in (401, 403):
                raise SesionVencida(f"X contestó {estado} en {op}: la sesión ya no sirve")
            if estado == 429:
                raise base.CuotaAgotada(f"X cortó por límite de uso en {op}")
            if estado == 404 and not cuerpo.strip():
                raise ErrorDeFuente(
                    f"{op} devolvió 404 vacío: el id de la operación quedó viejo, "
                    f"o X ahora le exige el token que genera su navegador")
            if estado in TRANSITORIOS and intento < REINTENTOS - 1:
                time.sleep(self._pausa * (intento + 2))
                continue
            if estado != 200:
                raise ErrorDeFuente(f"HTTP {estado} en {op}: "
                                    f"{cuerpo[:160].decode('utf-8', 'replace')}")

            try:
                return json.loads(cuerpo).get("data") or {}
            except json.JSONDecodeError:
                raise ErrorDeFuente(f"{op} contestó algo que no es JSON") from None

        raise ErrorDeFuente(f"{op} agotó los reintentos")

    def _anotar_cuota(self, op: str, cabeceras) -> None:
        """Anota lo que queda y, si se acabó, espera el reset o corta.

        Esperar y no abandonar es lo que hace que una franja rinda: la cuota se
        repone cada quince minutos, así que una franja de dos horas entra en
        ocho ventanas. Se corta sólo cuando el reset cae **después** del plazo,
        porque ahí esperar sería dormir hasta que el orquestador nos mate igual.
        """
        try:
            restantes = int(cabeceras.get("x-rate-limit-remaining"))
            reset = float(cabeceras.get("x-rate-limit-reset"))
        except (TypeError, ValueError):
            return
        self._cuota[op] = (restantes, reset)
        if restantes > RESERVA:
            return

        antes = time.time()
        aguardar_cuota(self._log, self._corrida, op, reset, restantes)
        if time.time() > antes:
            self._esperas += 1
            self._segundos_esperando += time.time() - antes

    # ── La interfaz ──────────────────────────────────────────────────────────

    def cuenta(self, handle: str) -> str | None:
        """El nombre visible de la cuenta, o `None` si no existe.

        Se resuelve contra la fuente y no se confía en lo que haya en `forum`:
        el nombre lo controla su dueño y cambia, el handle mucho menos.
        """
        data = self._pedir("UserByScreenName",
                           {"screen_name": handle, "withSafetyModeUserFields": True})
        res = ((data.get("user") or {}).get("result")) or {}
        if not res.get("rest_id"):
            return None
        legacy = res.get("legacy") or {}
        # X está mudando campos de `legacy` a bloques propios y todavía convive
        # con lo viejo; se mira en los dos lados en vez de apostar a uno.
        nombre = ((res.get("core") or {}).get("name") or legacy.get("name")
                  or handle)
        return str(nombre)[:200] or handle

    def publicaciones(self, handle: str, ventana: Ventana) -> Iterator[Publicacion]:
        """Pendiente: enumerar lo que publicó una cuenta en una ventana lejana
        necesita búsqueda, y la búsqueda necesita un navegador.

        Verificado el 2026-09-12: `SearchTimeline` contesta 404 con cuerpo vacío
        desde un cliente HTTP. Repitiendo la petición del navegador **tal cual**
        —con `x-client-transaction-id` y las cookies de Cloudflare— contesta 200,
        así que lo único que falta son esos tres controles anti-automatización.
        Generarlos es reimplementar el JavaScript ofuscado de X, y no se hace.

        La timeline sí anda sobre HTTP, pero pagina de lo nuevo a lo viejo y no
        acepta un rango: llegar a 2019 costó 210 pedidos por cuenta cuando se
        midió, con la cuota en 50 cada quince minutos.
        """
        raise NotImplementedError(
            "enumerar el catálogo de una cuenta necesita búsqueda, y la "
            "búsqueda necesita un navegador real; ver el README del módulo")

    def respuestas(self, tweet_id: str) -> Iterator[Respuesta]:
        """Las respuestas a un tweet, paginando la conversación.

        Es la operación que más se llama de todas, y por suerte es la de cuota
        más holgada: 150 cada quince minutos contra las 50 de las timelines.
        """
        cursor = None
        while True:
            variables = {
                "focalTweetId": tweet_id,
                "with_rux_injections": False,
                "includePromotedContent": False,
                "withCommunity": True,
                "withQuickPromoteEligibilityTweetFields": True,
                "withBirdwatchNotes": True,
                "withVoice": True,
                "withV2Timeline": True,
            }
            if cursor:
                variables["cursor"] = cursor
            lote, cursor = self._leer(self._pedir("TweetDetail", variables), tweet_id)
            yield from lote
            # Sin cursor no hay más. Sin nada nuevo tampoco: es la guarda contra
            # un cursor que se devuelve a sí mismo y deja el bucle girando.
            if not cursor or not lote:
                return

    # ── Parseo ───────────────────────────────────────────────────────────────

    def _leer(self, data: dict, raiz_id: str) -> tuple[list[Respuesta], str | None]:
        """Las respuestas de una página y el cursor para seguir.

        El tweet raíz se descarta: es publicación de la cuenta, va como nombre
        del hilo y no como mensaje.
        """
        timeline = (data.get("threaded_conversation_with_injections_v2")
                    or data.get("threaded_conversation_with_injections") or {})
        respuestas: list[Respuesta] = []
        siguiente = None

        for instruccion in timeline.get("instructions") or []:
            for entrada in instruccion.get("entries") or []:
                contenido = entrada.get("content") or {}
                tipo = contenido.get("entryType") or contenido.get("__typename")
                ident = entrada.get("entryId") or ""

                if tipo == "TimelineTimelineCursor":
                    if contenido.get("cursorType") == "Bottom":
                        siguiente = contenido.get("value")
                elif tipo == "TimelineTimelineItem":
                    if not ident.startswith("tweet-"):
                        continue
                    r = self._respuesta(contenido.get("itemContent") or {}, raiz_id)
                    if r:
                        respuestas.append(r)
                elif tipo == "TimelineTimelineModule":
                    # **Sólo los módulos de conversación.** X mete además un
                    # `tweetdetailrelatedtweets` con tweets que recomienda, que
                    # no son respuestas a nada: tragarlos metería contenido
                    # ajeno en el hilo sin que nadie lo note.
                    if not ident.startswith("conversationthread-"):
                        continue
                    for item in contenido.get("items") or []:
                        dentro = (item.get("item") or {}).get("itemContent") or {}
                        if dentro.get("cursorType") == "Bottom":
                            siguiente = siguiente or dentro.get("value")
                            continue
                        r = self._respuesta(dentro, raiz_id)
                        if r:
                            respuestas.append(r)

        return respuestas, siguiente

    def _respuesta(self, item: dict, raiz_id: str) -> Respuesta | None:
        res = (item.get("tweet_results") or {}).get("result") or {}
        if res.get("__typename") == "TweetWithVisibilityResults":
            res = res.get("tweet") or {}
        legacy = res.get("legacy") or {}
        if not legacy:
            return None

        ident = res.get("rest_id") or legacy.get("id_str")
        if not ident or str(ident) == str(raiz_id):
            return None

        # Los retweets se descartan acá y no se confía en ningún operador: si
        # dejara de aplicarse, el corpus se llenaría de texto ajeno duplicado
        # sin que nadie lo note.
        if legacy.get("retweeted_status_result") or \
                (legacy.get("full_text") or "").startswith("RT @"):
            self._retweets += 1
            return None

        fecha = _utc(legacy.get("created_at"))
        if fecha is None:
            return None

        # Arriba de 280 caracteres el texto completo viaja aparte y `full_text`
        # llega cortado. Leer sólo `full_text` truncaría el corpus en silencio.
        nota = (((res.get("note_tweet") or {}).get("note_tweet_results") or {})
                .get("result") or {}).get("text")
        if nota:
            self._largos += 1
        texto = nota or legacy.get("full_text") or ""
        if not texto.strip():
            return None

        return Respuesta(id=str(ident), texto=texto, fecha=fecha)
