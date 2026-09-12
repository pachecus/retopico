"""
Cliente de X sobre la sesión guardada: HTTP, cuota y parseo de la respuesta.

Habla con la misma API interna que usa el sitio, con las cookies de una sesión
iniciada a mano. No abre un navegador: `adaptador.py` no sabe nada de esto.

**Dos de las tres operaciones que hacen falta andan por acá.** Leer un perfil y
recorrer la timeline de una cuenta funcionan con HTTP común, verificado contra
la cuenta del proyecto. La **búsqueda** no: X la protege con un token que calcula
su propio JavaScript y con cookies de Cloudflare, así que esa parte —que es la
que arma la población, y se corre una vez por ventana— necesita un navegador de
verdad. Está pendiente; ver `poblacion()`.
"""

import json
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable, Iterator

from .. import base
from .cliente import (ErrorDeFuente, Tweet, Usuario, Ventana, departamento_de,
                      es_uruguayo, recomponer)

RUTA_SESION = Path(__file__).resolve().parent / "x_session.json"

GRAPHQL = "https://x.com/i/api/graphql"

# El bearer público del cliente web. No es un secreto: viaja en el bundle que
# sirve `abs.twimg.com`, igual para todo el mundo. Si algún día deja de andar,
# se saca de ahí buscando la cadena que empieza con `AAAAAAAA`.
BEARER = ("AAAAAAAAAAAAAAAAAAAAANRILgAAAAAAnNwIzUejRCOuH5E6I8xnZz4puTs%3D"
          "1Zv7ttfk8LF81IUq16cHjhLTvJu4FA33AGWWjCpTnA")

# Los identificadores de cada operación viven en el mismo bundle y **X los
# cambia cada tanto**. Cuando eso pase, todo esto empieza a dar 404: se
# reemplazan buscando `operationName:"UserTweets"` en ese archivo.
OPS = {
    "UserByScreenName": "KybxDj9RrADIITXlGG8kpw",
    "UserTweets": "OeFjWKHutsuyWXZGmLr02A",
}

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36")

PAUSA_SEGUNDOS = 1.5
TIMEOUT_SEGUNDOS = 45
REINTENTOS = 3
TRANSITORIOS = (500, 502, 503, 504)

# Cuántos pedidos dejar sin usar antes de cortar. Apurar el último margen es
# lo que hace que la cuenta cobre cara la corrida siguiente.
RESERVA = 5


class SesionVencida(base.ScraperInterrumpido):
    """Las cookies dejaron de servir. **No es un error de programa**: alguien
    tiene que volver a iniciar sesión a mano y guardar el archivo.

    Sale como INTERRUPTED y no como ERROR a propósito, pero el log tiene que
    gritarlo: si falla callado, el job de las 11:00 sigue cerrando «bien» todas
    las mañanas sin traer un solo mensaje.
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
        self._restantes: int | None = None

    def metricas(self) -> dict:
        return {
            "requests": self._pedidos,
            "retweets_descartados": self._retweets,
            "tweets_largos": self._largos,
            "cuota_restante": self._restantes,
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

            self._anotar_cuota(cabeceras)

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

    def _anotar_cuota(self, cabeceras) -> None:
        """X dice en cada respuesta cuánto queda. Cortar antes de agotarlo deja
        la cuenta en mejores condiciones para la corrida siguiente."""
        try:
            self._restantes = int(cabeceras.get("x-rate-limit-remaining"))
        except (TypeError, ValueError):
            return
        if self._restantes <= RESERVA:
            raise base.CuotaAgotada(
                f"quedan {self._restantes} pedidos de la ventana de X")

    # ── Perfiles ─────────────────────────────────────────────────────────────

    def perfil(self, handle: str) -> Usuario | None:
        """El perfil de una cuenta, o `None` si no existe o no es uruguaya.

        Es lo que decide quién entra a la población: la ubicación es texto libre
        que escribió su dueño, y de ahí sale también el departamento.
        """
        data = self._pedir("UserByScreenName",
                           {"screen_name": handle, "withSafetyModeUserFields": True})
        res = ((data.get("user") or {}).get("result")) or {}
        if res.get("__typename") not in ("User", None) or not res.get("rest_id"):
            return None

        legacy = res.get("legacy") or {}
        # X mudó algunos campos de `legacy` a bloques propios y todavía convive
        # con lo viejo; se mira en los dos lados en vez de apostar a uno.
        ubicacion = ((res.get("location") or {}).get("location")
                     or legacy.get("location") or "")
        nombre = ((res.get("core") or {}).get("screen_name")
                  or legacy.get("screen_name") or handle)

        if not es_uruguayo(ubicacion):
            return None
        return Usuario(handle=nombre,
                       departamento=departamento_de(ubicacion),
                       ubicacion=ubicacion.strip()[:200])

    def id_de(self, handle: str) -> str | None:
        """El identificador numérico, que es lo que pide la timeline."""
        data = self._pedir("UserByScreenName",
                           {"screen_name": handle, "withSafetyModeUserFields": True})
        return ((data.get("user") or {}).get("result") or {}).get("rest_id")

    # ── Timelines ────────────────────────────────────────────────────────────

    def pagina(self, user_id: str, cursor: str | None = None
               ) -> tuple[list[Tweet], str | None]:
        """Una página de la timeline y el cursor para seguir hacia atrás.

        `None` de cursor significa que no hay más. X pagina de lo nuevo a lo
        viejo, así que quien llame decide cuándo dejar de pedir.
        """
        variables = {"userId": user_id, "count": 100,
                     "includePromotedContent": False, "withVoice": False}
        if cursor:
            variables["cursor"] = cursor
        data = self._pedir("UserTweets", variables)
        return self._leer(data)

    def _leer(self, data: dict) -> tuple[list[Tweet], str | None]:
        raiz = (((data.get("user") or {}).get("result") or {})
                .get("timeline") or {}).get("timeline") or {}
        tweets: list[Tweet] = []
        siguiente = None

        for instruccion in raiz.get("instructions") or []:
            for entrada in instruccion.get("entries") or []:
                contenido = entrada.get("content") or {}
                tipo = contenido.get("entryType") or contenido.get("__typename")

                if tipo == "TimelineTimelineCursor":
                    # El de abajo es el que sigue hacia el pasado.
                    if contenido.get("cursorType") == "Bottom":
                        siguiente = contenido.get("value")
                elif tipo == "TimelineTimelineItem":
                    t = self._tweet(contenido.get("itemContent") or {})
                    if t:
                        tweets.append(t)
                elif tipo == "TimelineTimelineModule":
                    # Un hilo que la cuenta se escribió a sí misma viene
                    # agrupado. Sus mensajes son mensajes igual.
                    for item in contenido.get("items") or []:
                        t = self._tweet(((item.get("item") or {})
                                         .get("itemContent")) or {})
                        if t:
                            tweets.append(t)

        return tweets, siguiente

    def _tweet(self, item: dict) -> Tweet | None:
        """Un tweet, o `None` si es un retweet o no se lo puede fechar."""
        res = (item.get("tweet_results") or {}).get("result") or {}
        # Los tweets con restricciones de visibilidad vienen envueltos.
        if res.get("__typename") == "TweetWithVisibilityResults":
            res = res.get("tweet") or {}

        legacy = res.get("legacy") or {}
        if not legacy:
            return None

        # Los retweets se descartan acá y no se confía en `-filter:retweets`:
        # si el operador dejara de aplicarse, el corpus se llenaría de texto
        # ajeno duplicado sin que nadie lo note.
        if legacy.get("retweeted_status_result") or \
                (legacy.get("full_text") or "").startswith("RT @"):
            self._retweets += 1
            return None

        fecha = _utc(legacy.get("created_at"))
        ident = res.get("rest_id") or legacy.get("id_str")
        if fecha is None or not ident:
            return None

        # Arriba de 280 caracteres el texto completo viaja aparte y `full_text`
        # llega cortado. Leer sólo `full_text` truncaría el corpus en silencio.
        nota = (((res.get("note_tweet") or {}).get("note_tweet_results") or {})
                .get("result") or {}).get("text")
        if nota:
            self._largos += 1
        texto = recomponer(nota or legacy.get("full_text") or "").strip()
        if not texto:
            return None

        return Tweet(id=str(ident), texto=texto, fecha=fecha)

    # ── Lo que todavía no ────────────────────────────────────────────────────

    def poblacion(self, ventana: Ventana) -> dict[str, list[Usuario]]:
        """Pendiente: necesita búsqueda, y la búsqueda necesita un navegador.

        Verificado el 2026-09-12: `SearchTimeline` contesta 404 con cuerpo vacío
        desde un cliente HTTP. Repitiendo la petición del navegador **tal cual**
        —con `x-client-transaction-id` y las cookies de Cloudflare— contesta 200,
        así que lo único que falta son esos tres controles anti-automatización.
        Generarlos es reimplementar el JavaScript ofuscado de X y no se va a
        hacer: la vía es un navegador real que los produzca por su cuenta.
        """
        raise NotImplementedError(
            "armar la población necesita búsqueda, y la búsqueda necesita "
            "un navegador real; ver el README del módulo")

    def tweets(self, handles: list[str], dia: str) -> Iterable[Tweet]:
        """Pendiente de decidir cómo se recorre: la timeline pagina de lo nuevo
        a lo viejo, así que llegar a una ventana lejana cuesta atravesar todo lo
        posterior. Se resuelve con el primer usuario medido de verdad."""
        raise NotImplementedError("falta decidir el recorrido de las timelines")
