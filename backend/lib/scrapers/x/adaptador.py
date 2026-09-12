"""
Scraper de X. El foro es un departamento, el hilo un día y los mensajes son los
tweets que esa gente escribió ese día.

Los departamentos se leen de `forum`: `external_id_f` es el nombre —`Montevideo`,
`montevideo`, `Sin especificar`— y se compara sin distinguir mayúsculas.

**Usa `recorrer()`**, a diferencia de Reddit. Acá la unidad que se le pide a la
fuente es exactamente el par que se guarda —la gente de un departamento en un
día—, así que el hilo se cierra apenas termina su consulta y no hace falta
juntar el año entero en memoria antes de poder guardar nada.

Lo que X no da es catálogo: nadie dice cuántos tweets tiene un día antes de
pedirlo. El salteo se apoya en otra cosa, que está en `hilos()`.
"""

from datetime import datetime, timedelta, timezone

from .. import base
from .cliente import (SIN_ESPECIFICAR, Cliente, ErrorDeFuente, dia_uy,
                      recomponer)

# El `name_sm` que atiende, normalizado. Tiene que coincidir con la fila de
# `social_media`, que todavía no existe: se crea al dar de alta la red.
RED = "x"

# La revisión de un día terminado. No sale de preguntarle nada a la fuente: un
# día pasado no puede recibir tweets nuevos, y eso ya lo afirma
# `ventana_del_corpus` cuando dice que un año cerrado cierra de verdad.
#
# Es lo que hace que saltear un día ya bajado cueste **cero pedidos**, que es
# justo lo que en las otras cuatro redes da el catálogo.
#
# Lo que no detecta son los borrados: si alguien borra un tweet de un día ya
# cerrado, la copia nuestra queda. Se asume a propósito; perseguirlo costaría
# rebajar el año entero todas las noches.
CERRADO = "cerrado"

# `thread.name_t` es VARCHAR(200).
TITULO_MAX = 200

# Cada cuántos tweets se mira el reloj dentro de un mismo día. Entre días lo
# controla `recorrer()`; esto es para el día que se hace largo.
CADA = 200


class AdaptadorX:
    """Traduce la población y las consultas por día a la interfaz del esqueleto."""

    def __init__(self, cliente: Cliente, corrida: base.Corrida):
        self._cli = cliente
        self._corrida = corrida
        self._poblacion: dict[str, list] | None = None
        # Qué foro se está recorriendo. `mensajes()` no recibe el foro, así que
        # lo deja anotado `hilos()`. Se apoya en que `recorrer()` consume el
        # generador de a un hilo por vez, igual que ya hace UruguayMilitaria.
        self._foro: base.Foro | None = None
        self._duplicados = 0
        self._vacios = 0
        self._dias_sin_nadie = 0

    def metricas(self) -> dict:
        propias = {
            "tweets_repetidos": self._duplicados,
            "tweets_vacios": self._vacios,
            "dias_sin_poblacion": self._dias_sin_nadie,
            "poblacion": sum(len(u) for u in (self._poblacion or {}).values()),
        }
        fuente = self._cli.metricas() if hasattr(self._cli, "metricas") else {}
        return {**propias, **fuente}

    # ── Población ────────────────────────────────────────────────────────────

    def _cargar(self) -> dict[str, list]:
        """La población de la ventana, una sola vez por corrida.

        Puede costar miles de pedidos la primera vez que se arma un año; de ahí
        en más sale de la caché del cliente. Si se corta a la mitad sube el
        `ScraperInterrumpido` y la corrida cierra en INTERRUPTED, que es lo que
        corresponde: no se recolectó nada todavía.
        """
        if self._poblacion is None:
            self._poblacion = self._cli.poblacion(self._corrida.ventana)
            self._corrida.log.info(
                "poblacion",
                anio=self._corrida.ventana[0].year,
                cuentas=sum(len(u) for u in self._poblacion.values()),
                departamentos=len(self._poblacion),
            )
        return self._poblacion

    def _usuarios(self, foro: base.Foro) -> list:
        poblacion = self._cargar()
        clave = (foro.external_id or "").strip().casefold()
        for depto, usuarios in poblacion.items():
            if depto.casefold() == clave:
                return usuarios
        return []

    # ── La interfaz ──────────────────────────────────────────────────────────

    def resolver(self, foro: base.Foro) -> base.Foro | None:
        """Confirma que el departamento es uno de los que conoce la población.

        Un departamento sin nadie **no es un error**: cierra limpio con cero
        mensajes, igual que un dump vacío en Reddit. Que no haya uruguayos de
        Flores en la población es un dato, no una falla.
        """
        clave = (foro.external_id or "").strip().casefold()
        if not clave:
            return None
        conocidos = {d.casefold(): d for d in self._cargar()}
        conocidos.setdefault(SIN_ESPECIFICAR.casefold(), SIN_ESPECIFICAR)
        nombre = conocidos.get(clave)
        if nombre is None:
            self._corrida.log.warning("departamento_desconocido",
                                      id=foro.external_id)
            return None
        return foro._replace(nombre=nombre)

    def hilos(self, foro: base.Foro):
        """Un hilo por día de la ventana, sin pedirle nada a la fuente.

        A diferencia de las otras cuatro redes acá el catálogo no se consulta:
        se enumera. Los días del año se saben de antemano, y lo único que hay
        que decir de cada uno es si ya está cerrado.

        El día en curso va sin revisión para que se rehaga cada noche: todavía
        puede recibir tweets.
        """
        self._foro = foro
        inicio, fin = self._corrida.ventana
        hoy = dia_uy(datetime.now(timezone.utc).replace(tzinfo=None))

        momento = inicio
        while momento < fin:
            clave = dia_uy(momento)
            yield base.Hilo(
                external_id=clave,
                nombre=f"{foro.nombre} {clave}"[:TITULO_MAX],
                fecha=momento,
                revision=CERRADO if clave < hoy else None,
            )
            momento += timedelta(days=1)

    def mensajes(self, hilo: base.Hilo, ventana: tuple[datetime, datetime]):
        """Los tweets de ese departamento en ese día.

        La deduplicación por id es dentro de la corrida y el id **nunca se
        guarda**: la fuente pagina, y si la lista se mueve entre páginas un
        tweet puede venir dos veces. Sin esto `insertar_mensajes` los tomaría
        por dos personas distintas escribiendo lo mismo, que es el caso que su
        `Counter` respeta a propósito.
        """
        usuarios = self._usuarios(self._foro) if self._foro else []
        if not usuarios:
            self._dias_sin_nadie += 1
            return [], True

        handles = [u.handle for u in usuarios]
        vistos: set[str] = set()
        mensajes: list[tuple[str, datetime]] = []

        try:
            for tweet in self._cli.tweets(handles, hilo.external_id):
                if tweet.id in vistos:
                    self._duplicados += 1
                    continue
                vistos.add(tweet.id)

                texto = recomponer(tweet.texto).strip()
                if not texto:
                    # Un tweet que era sólo una imagen o un enlace.
                    self._vacios += 1
                    continue
                mensajes.append((texto, tweet.fecha))

                if len(vistos) % CADA == 0 and self._corrida.vencido():
                    return mensajes, False
        except ErrorDeFuente as e:
            self._corrida.log.warning("dia_cortado", dia=hilo.external_id,
                                      error=str(e))
            return mensajes, False

        return mensajes, True


def ejecutar(session, id_sm: int, log, plazo: datetime | None = None,
             armar_cliente=None) -> None:
    """Punto de entrada del orquestador.

    `armar_cliente` es para las pruebas. Sin cuota que se agote, un INTERRUPTED
    es que no alcanzó la franja; el reset de las 00:30 lo devuelve a READY para
    seguir donde quedó.
    """
    def armar(corrida: base.Corrida) -> AdaptadorX:
        if armar_cliente is not None:
            cliente = armar_cliente(corrida)
        else:
            from .cliente_sesion import ClienteSesion
            cliente = ClienteSesion(log, corrida)
        return AdaptadorX(cliente, corrida)

    base.correr(session, id_sm, log, plazo, armar)
