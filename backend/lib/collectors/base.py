"""Las piezas que comparten las seis redes.

No es un armazón donde se enchufa un recolector: son piezas que cada uno llama.
`recorrer()` sirve a las fuentes que se paginan; las que no usan `abrir()` y
`Corrida` directo, y se llevan igual la ventana, la reconciliación y las marcas.
"""

from dataclasses import dataclass, field
from datetime import datetime
from typing import Iterable, NamedTuple, Protocol

from ..db_manager import crud
from . import lang_detect


class RecolectorInterrumpido(Exception):
    """Lo cortó un límite, no un error. El orquestador lo cierra en INTERRUPTED.

    Vuelve solo a READY en el reset diario.
    """


class CuotaAgotada(RecolectorInterrumpido):
    """Se acabó el presupuesto de la fuente para hoy."""


class PlazoVencido(RecolectorInterrumpido):
    """Se acabó la franja del job."""


class Foro(NamedTuple):
    """Un canal, un subreddit, un foro. Sale de una fila de `forum`."""
    id_f: int
    external_id: str
    nombre: str


class Hilo(NamedTuple):
    """Un video, un post, un hilo.

    `revision` es lo que la fuente diga sobre cuánto contiene: un conteo, una
    fecha de última actividad, o None si no informa nada. Se compara por
    igualdad contra la guardada; nadie la interpreta.
    """
    external_id: str
    nombre: str
    fecha: datetime | None = None
    revision: str | None = None


Mensaje = tuple[str, datetime]


class Adaptador(Protocol):
    """Adapta una red a la interfaz que entiende el esqueleto.

    Los tres métodos son lo único que cada red escribe; todo lo demás es
    compartido. El nombre es el patrón: no recolecta, traduce.
    """

    def resolver(self, foro: Foro) -> Foro | None:
        """Confirma que el foro existe y devuelve su nombre actualizado,
        o None si no se pudo resolver."""

    def hilos(self, foro: Foro) -> Iterable[Hilo]:
        """El catálogo del foro.

        Puede saltear lo publicado **después** de la ventana: un mensaje no
        puede ser anterior a su hilo. Lo anterior no, nunca: un video de 2019
        puede tener comentarios de 2026.
        """

    def metricas(self) -> dict:
        """Opcional. Lo que esta red quiera sumar al resumen de la corrida:
        cuota consumida, páginas pedidas, lo que sea. Si no está, no se agrega
        nada."""

    def guardado(self, hilo: Hilo) -> dict:
        """Opcional. Argumentos extra para `Corrida.guardar()` del hilo que
        `mensajes()` acaba de leer, como `rango` o `forzar`. Si no está, se
        guarda como siempre."""

    def mensajes(self, hilo: Hilo, ventana: tuple[datetime, datetime]
                 ) -> tuple[list[Mensaje], bool]:
        """`(mensajes, completo)`. La ventana es una ayuda para no acumular lo
        que va a descartarse; el filtro de verdad lo aplica `Corrida.guardar()`.

        `completo=False` significa que se cortó por un error real. Los mensajes
        que traiga igual se guardan, pero el hilo no se marca terminado.
        """


@dataclass
class Corrida:
    """El estado de una corrida y las operaciones que tocan la base.

    Todo recolector trabaja contra una de estas, se paginen catálogos o no.
    """

    session: object
    log: object
    ventana: tuple[datetime, datetime]   # [inicio, fin) del año en curso
    ventana_cambiada: datetime
    plazo: datetime | None
    # La fuente pide cortar acá cuando se queda sin cuota o sin tiempo. Se
    # levanta recien despues de guardar el hilo en curso.
    corte: RecolectorInterrumpido | None = None
    stats: dict = field(default_factory=lambda: {
        "foros": 0, "hilos_vistos": 0, "hilos_procesados": 0,
        "hilos_salteados": 0, "hilos_parciales": 0, "mensajes": 0,
        "foros_completos": 0, "imagenes_sacadas": 0, "mensajes_recortados": 0,
    })

    # ── Plazo ────────────────────────────────────────────────────────────────

    def vencido(self) -> bool:
        """Si ya pasó la franja. No lanza: las fuentes lo consultan a mitad de
        una paginación larga para devolver lo que llevan en vez de perderlo."""
        return self.plazo is not None and datetime.now() >= self.plazo

    def pedir_corte(self, motivo: RecolectorInterrumpido) -> None:
        """La fuente avisa que no puede seguir. El bucle corta **después** de
        guardar el hilo en curso, así lo ya bajado no se pierde.

        Un video grande son miles de páginas: dejar que la excepción suba en el
        medio tiraría horas de trabajo.
        """
        self.corte = motivo

    def controlar_plazo(self) -> None:
        """Lanza si hay que cortar. Se llama entre hilos, nunca a mitad de un
        commit: cortar ahí dejaría la marca sin sus mensajes."""
        if self.corte is not None:
            raise self.corte
        if self.vencido():
            raise PlazoVencido(f"venció la franja ({self.plazo:%H:%M})")

    # ── Decisión de saltear ──────────────────────────────────────────────────

    def al_dia(self, marca: datetime | None, guardada: str | None,
               actual: str | None) -> bool:
        """Si este hilo se puede saltear sin abrirlo.

        Pide tres cosas: que la última pasada haya terminado, que haya sido bajo
        la ventana vigente, y que la fuente siga diciendo lo mismo. Si la fuente no
        informa nada (`actual is None`) no hay con qué comparar y se abre.
        """
        if marca is None or actual is None:
            return False
        if marca < self.ventana_cambiada:
            return False
        return guardada == actual

    # ── Escritura ────────────────────────────────────────────────────────────

    def guardar(self, id_t: int, mensajes: list[Mensaje], completo: bool,
                revision: str | None, *,
                rango: tuple[datetime, datetime] | None = None,
                forzar: bool = False, **contexto) -> int:
        """Guarda el lote y cierra el hilo, **en una sola transacción**.

        Sin `rango`, no borra ni descarta nada. Como el recolector relee el hilo
        entero cada vez, lo único que hace es preguntar cuántas copias de cada
        mensaje ya tiene y agregar las que falten: si la fuente trae siete y hay
        seis, entra una. Seis personas escribiendo lo mismo en el mismo segundo
        son seis mensajes y los seis quedan.

        Con `rango`, trabaja sobre ese rango en vez de la ventana, y una lectura
        completa además **borra** lo guardado que la fuente ya no trae
        (`crud.reconciliar_mensajes`). Si eso activa el freno, el hilo no se
        toca: queda sin marca y se registra como frenado. `forzar` saltea el
        freno. Una lectura incompleta con `rango` sólo agrega, como siempre.

        Cada mensaje nuevo se clasifica por idioma al insertarse. Va acá y no en
        cada adaptador porque este método es el único camino a la base: las seis
        redes lo ganan sin tocar nada. Si el clasificador no está disponible, la
        fila queda con `language_m` en NULL y la corrida no se cae — el idioma es
        metadata secundaria.

        Un hilo incompleto guarda igual lo que bajó, y queda con la marca en
        NULL para rehacerse entero. No se pierde el trabajo.

        Si la marca avanzara sin los mensajes, la corrida siguiente arrancaría
        desde una marca que miente y esos mensajes no se recuperarían nunca.
        """
        recortados_antes = self.stats["mensajes_recortados"]
        borrados = 0
        if rango is not None and completo:
            r = crud.reconciliar_mensajes(
                self.session, id_t, mensajes, rango,
                idioma_de=lang_detect.detectar, contadores=self.stats,
                forzar=forzar)
            if r.frenado:
                crud.marcar_hilo_incompleto(self.session, id_t)
                self.session.commit()
                self._sumar("hilos_frenados")
                self.log.warning("hilo_frenado", id_t=id_t, guardados=r.guardados,
                                 a_borrar=r.borrados, **contexto)
                return 0
            insertados, borrados = r.insertados, r.borrados
        else:
            limites = rango or self.ventana
            existentes = crud.mensajes_existentes(self.session, id_t, limites)
            insertados = crud.insertar_mensajes(
                self.session, id_t, mensajes, existentes, limites,
                idioma_de=lang_detect.detectar, contadores=self.stats)
        if self.stats["mensajes_recortados"] > recortados_antes:
            self.log.warning("mensaje_recortado", id_t=id_t,
                             cantidad=self.stats["mensajes_recortados"] - recortados_antes)

        if completo:
            crud.marcar_hilo_completo(self.session, id_t, datetime.now(), revision)
            self.stats["hilos_procesados"] += 1
        else:
            crud.marcar_hilo_incompleto(self.session, id_t)
            self.stats["hilos_parciales"] += 1

        self.session.commit()
        self.stats["mensajes"] += insertados
        if borrados:
            self._sumar("mensajes_borrados", borrados)

        if insertados or borrados or not completo:
            evento = self.log.info if completo else self.log.warning
            extra = {"borrados": borrados} if borrados else {}
            evento("hilo" if completo else "hilo_parcial",
                   insertados=insertados, **extra, **contexto)
        return insertados

    def _sumar(self, clave: str, cantidad: int = 1) -> None:
        """Para contadores que sólo usan algunas redes: no aparecen en el
        resumen de las que nunca los tocan."""
        self.stats[clave] = self.stats.get(clave, 0) + cantidad

    def cerrar_foro(self, id_f: int, limpio: bool, **contexto) -> None:
        """Avanza la marca del foro sólo si la pasada fue entera y ningún
        hilo quedó a medias. Es lo que hace que la frontera del corpus no mienta.
        """
        if limpio:
            crud.marcar_foro_completo(self.session, id_f, datetime.now())
            self.session.commit()
            self.stats["foros_completos"] += 1
        else:
            self.log.warning("foro_incompleto", **contexto)

    def resumen(self, **extra) -> None:
        """El resumen no puede fallar: se escribe al final de horas de trabajo.

        Si una red devuelve en `metricas()` una clave que ya usan las
        estadísticas, se le antepone `fuente_` y se avisa, en vez de reventar
        con un `TypeError` y perder el resumen entero.
        """
        choques = set(extra) & set(self.stats)
        if choques:
            self.log.warning("metricas_pisan_stats", claves=sorted(choques))
            extra = {(f"fuente_{k}" if k in choques else k): v
                     for k, v in extra.items()}
        self.log.info("resumen", anio=self.ventana[0].year,
                      total_en_base=crud.total_mensajes(self.session),
                      **self.stats, **extra)


def abrir(session, log, plazo: datetime | None) -> Corrida:
    """Arma la corrida leyendo la ventana de `config`."""
    corrida = Corrida(
        session=session, log=log,
        ventana=crud.ventana_del_corpus(session),
        ventana_cambiada=crud.ventana_cambiada_en(session),
        plazo=plazo,
    )
    # Una vez por corrida y no por mensaje: si falta py3langid, todo el lote
    # queda sin idioma y conviene verlo en el log en vez de deducirlo de una
    # columna vacía.
    hay_idioma, motivo = lang_detect.disponible()
    log.info("inicio", anio=corrida.ventana[0].year,
             plazo=plazo.isoformat() if plazo else None,
             idioma=hay_idioma)
    if not hay_idioma:
        log.warning("sin_deteccion_idioma", motivo=motivo)
    return corrida


def recorrer(corrida: Corrida, id_sm: int, adaptador: Adaptador) -> None:
    """El bucle de las fuentes que se paginan.

    Los foros van en el orden que da `crud`: el que hace más que no
    completa, primero. Sin esa rotación, si la corrida siempre se corta en el
    mismo lugar los últimos no se recorren nunca.
    """
    for fila in crud.foros_a_recorrer(corrida.session, id_sm):
        if not fila.external_id_f:
            corrida.log.warning("foro_sin_id", foro=fila.name_f)
            continue

        corrida.controlar_plazo()
        foro = Foro(fila.id_f, fila.external_id_f, fila.name_f)
        info = adaptador.resolver(foro)
        if info is None:
            corrida.log.warning("foro_sin_resolver", id=foro.external_id)
            continue

        if info.nombre != fila.name_f:
            crud.renombrar_foro(corrida.session, fila.id_f, info.nombre)
            corrida.session.commit()

        corrida.stats["foros"] += 1
        _recorrer_foro(corrida, adaptador, foro._replace(nombre=info.nombre))

    # Si el último foro pidió el corte, el bucle termina sin pasar por
    # `controlar_plazo`: sin esto la corrida cerraría como completa.
    corrida.controlar_plazo()


def _recorrer_foro(corrida: Corrida, adaptador: Adaptador, foro: Foro) -> None:
    conocidos = crud.hilos_del_foro(corrida.session, foro.id_f)
    # El catálogo puede devolver el mismo hilo dos veces: en cualquier API
    # paginada, si la lista cambia mientras se camina, un elemento del borde
    # aparece en dos páginas. Sin esto el segundo intenta crearse de nuevo y
    # choca contra el índice único, tirando la corrida entera a ERROR.
    vistos: set[str] = set()
    limpio = True

    for hilo in adaptador.hilos(foro):
        corrida.controlar_plazo()
        if hilo.external_id in vistos:
            continue
        vistos.add(hilo.external_id)
        corrida.stats["hilos_vistos"] += 1

        id_t, marca, guardada = conocidos.get(hilo.external_id, (None, None, None))
        if id_t is None:
            id_t = crud.crear_hilo(corrida.session, foro.id_f,
                                   hilo.external_id, hilo.nombre, hilo.fecha)
            corrida.session.commit()
        elif corrida.al_dia(marca, guardada, hilo.revision):
            corrida.stats["hilos_salteados"] += 1
            continue

        mensajes, completo = adaptador.mensajes(hilo, corrida.ventana)
        limpio = limpio and completo
        extra = adaptador.guardado(hilo) if hasattr(adaptador, "guardado") else {}
        corrida.guardar(id_t, mensajes, completo, hilo.revision,
                        foro=foro.nombre, hilo=hilo.nombre[:60], **extra)

        # Recién ahora: lo que la fuente alcanzó a bajar ya está commiteado.
        if corrida.corte is not None:
            corrida.cerrar_foro(foro.id_f, False, foro=foro.nombre)
            raise corrida.corte

    # `corte` puede haberse pedido desde el propio generador del catálogo, que
    # termina sin yield: la caminata quedó a medias y el foro no está cubierto.
    corrida.cerrar_foro(foro.id_f, limpio and corrida.corte is None, foro=foro.nombre)
    if corrida.corte is not None:
        raise corrida.corte


def correr(session, id_sm: int, log, plazo: datetime | None, armar_adaptador,
           caminar=recorrer) -> None:
    """Abre la corrida, la recorre entera y la cierra en el estado que toque.

    **Las tres salidas son el contrato con el orquestador** —volver cierra en
    FINISHED, `RecolectorInterrumpido` en INTERRUPTED, cualquier otra excepción en
    ERROR— y por eso van escritas una sola vez. Repetidas en cada red, tarde o
    temprano una se olvida el resumen en el camino de error y pierde el progreso
    de la corrida, u otra atrapa de más y convierte un ERROR en FINISHED.

    `armar_adaptador(corrida)` lo construye cada red: es lo que absorbe que unas
    tengan cliente con estado y cuota, y otras nada más que `requests`.

    `caminar` es el recorrido, y por defecto es `recorrer()`. Va como parámetro
    porque no toda fuente entra en ese molde —Reddit llega como un stream por
    fecha y agrupa en memoria—, y así el contrato de arriba no se duplica.
    """
    corrida = abrir(session, log, plazo)
    adaptador = armar_adaptador(corrida)

    def cerrar(estado: str) -> None:
        extra = adaptador.metricas() if hasattr(adaptador, "metricas") else {}
        corrida.resumen(cerrado=estado, **extra)

    try:
        caminar(corrida, id_sm, adaptador)
    except RecolectorInterrumpido:
        cerrar("interrumpido")
        raise
    except Exception:
        cerrar("error")
        raise

    cerrar("completo")
