"""
Recolector de Montevideo Portal. El foro es una sección —Noticias, Deportes,
Pantallazo—, el hilo un artículo y los mensajes los comentarios.

El portal no tiene catálogo: se bisecta dónde empieza y termina el año y se
sondea id por id.

**Trae su propio recorrido**, como Reddit: `recorrer()` pide los hilos de un
foro, y la sección de un artículo no se sabe hasta pedirla.
"""

from datetime import datetime

from .. import base
from ...db_manager import crud
from .cliente import ClienteMvdPortal, ErrorDeFuente, limpiar, momento

# El `name_sm` que atiende, tal como está escrito en `social_media` (id_sm=102).
RED = "montevideo portal"

# Sólo para que se lean bien: el foro se identifica por el tramo de la URL.
NOMBRES = {
    "Ciencia-y-Tecnologia": "Ciencia y Tecnología",
    "Tiempo-libre": "Tiempo libre",
    "Negocios-y-Tendencias": "Negocios y Tendencias",
    "Modo-saludable": "Modo saludable",
    "En-Perspectiva": "En Perspectiva",
    "Gastronomia": "Gastronomía",
    "Conteudo-em-portugues": "Conteúdo em português",
    "SIN-CATEGORIZAR": "Sin categorizar",
}


def nombre_de_seccion(seccion: str) -> str:
    return NOMBRES.get(seccion) or seccion.replace("-", " ")


# Cada cuántos ids se mira el plazo y se suelta la caché de páginas.
LOTE = 120

# Un cuarto de los ids no tiene fecha. El hueco más ancho visto fue de 4.
SALTO_MAXIMO = 25
TANDA_BISECCION = 5

# Cuánto se ensancha el año para cada lado. En los bordes las fechas se
# entreveran unos diez ids, así que un artículo del 1 de enero puede quedar por
# debajo del corte y no caminarse nunca. Los años consecutivos se pisan y el
# artículo se visita en los dos; `preparar()` lo reconoce y no lo duplica.
MARGEN_FRONTERA = 25


class AdaptadorMvdPortal:
    """Traduce el portal a la interfaz del esqueleto."""

    def __init__(self, cliente: ClienteMvdPortal, corrida: base.Corrida):
        self._cli = cliente
        self._corrida = corrida
        self._rango_anio: tuple[int, int] | None = None
        # La sonda **es** la página 1; sin esto `mensajes()` la pediría de nuevo.
        self._cache: dict[str, dict] = {}
        self._foros: dict[str, int] = {}        # sección → id_f
        self._con_hilos: set[int] = set()       # foros que recibieron algo
        self._conocidos: dict[str, tuple] = {}  # uc → (id_f, id_t, marca, rev)
        self._id_sm = 0
        self._sin_ficha = 0
        self._sin_abrir = 0
        self._sin_titulo = 0
        self._repetidos = 0
        self._vacios = 0
        self._sin_fecha = 0
        self._paginas_faltantes = 0

    def metricas(self) -> dict:
        return {
            "pedidos": self._cli.pedidos,
            "reintentos": self._cli.reintentos,
            "bloqueados_403": self._cli.bloqueados,
            "paginas_extra": self._cli.paginas_extra,
            "hilos_sin_abrir": self._sin_abrir,
            "hilos_sin_titulo": self._sin_titulo,
            "hilos_sin_seccion": self._sin_ficha,
            "paginas_faltantes": self._paginas_faltantes,
            "mensajes_repetidos": self._repetidos,
            "mensajes_vacios": self._vacios,
            "mensajes_sin_fecha": self._sin_fecha,
        }

    # ── fronteras del año ───────────────────────────────────────────────────

    def _bisecar(self, objetivo: str, bajo: int, alto: int) -> int:
        """Un id cerca de donde el año cruza `objetivo`. **No es exacto.**

        Los ids siguen la fecha en grande pero no al id: en la frontera de julio
        de 2019 hay diez con junio y julio entreverados. Alcanza igual porque de
        esto sólo dependen las puntas del año —unos pocos artículos del borde
        entran o no—; el foro sale de la sección y no de acá.
        """
        while alto - bajo > 1:
            if self._corrida.vencido():
                raise base.PlazoVencido("venció la franja bisecando el año")
            medio = (bajo + alto) // 2
            hallado = self._fechado_desde(medio)
            if hallado is None or hallado[0] >= alto:
                alto = medio
                continue
            id_real, fecha = hallado
            if fecha < objetivo:
                bajo = id_real
            else:
                alto = id_real
        return alto

    def _fechado_desde(self, uc: int) -> tuple[int, str] | None:
        """El primer id `>= uc` con fecha.

        Pide de a tandas pero devuelve el menor, así el resultado no depende de
        en qué orden contestaron.
        """
        for arranque in range(uc, uc + SALTO_MAXIMO, TANDA_BISECCION):
            ucs = list(range(arranque,
                             min(arranque + TANDA_BISECCION, uc + SALTO_MAXIMO)))
            for candidato, fecha in zip(ucs, self._cli.fechas(ucs)):
                if fecha is not None:
                    return candidato, fecha
        return None

    def _rango(self) -> tuple[int, int]:
        """Los ids a caminar: el año más `MARGEN_FRONTERA` para cada lado.

        Se bisecta una vez por corrida. Lo que sobra del margen lo descarta el
        filtro de la ventana, que es donde vive esa regla.
        """
        if self._rango_anio is None:
            anio = self._corrida.ventana[0].year
            # Los ids entre ~400.000 y ~665.000 son todos 404.
            piso, techo = 665_000, 1_200_000
            desde = max(piso, self._bisecar(f"{anio}-01-01", piso, techo)
                        - MARGEN_FRONTERA)
            hasta = self._bisecar(f"{anio + 1}-01-01", desde, techo) \
                + MARGEN_FRONTERA
            self._rango_anio = (desde, hasta)
            self._corrida.log.info("rango", anio=anio, desde=desde, hasta=hasta,
                                   ids=hasta - desde)
        return self._rango_anio

    # ── interfaz del esqueleto ──────────────────────────────────────────────

    def preparar(self, id_sm: int) -> None:
        """Carga los foros y los hilos conocidos de **toda la red**.

        De toda la red y no de un foro porque la sección de un artículo cambia
        con el tiempo —el portal manda lo viejo a `Archivo`—: buscándolo sólo en
        el foro de su sección de hoy, el que se mudó se duplicaría.
        """
        self._id_sm = id_sm
        for foro in crud.foros_a_recorrer(self._corrida.session, id_sm):
            if foro.external_id_f:
                self._foros[foro.external_id_f] = foro.id_f
                self._corregir_nombre(foro)
            hilos = crud.hilos_del_foro(self._corrida.session, foro.id_f)
            if hilos:
                self._con_hilos.add(foro.id_f)
            for ext, datos in hilos.items():
                self._conocidos[ext] = (foro.id_f, *datos)
        self._corrida.session.commit()
        self._corrida.stats["foros"] = len(self._foros)

    def _corregir_nombre(self, foro) -> None:
        """Pone el nombre que corresponde a la sección, si difiere del guardado.

        Sin esto el nombre queda como lo dejó la creación: el foro cargado a
        mano se quedaría con el identificador crudo. Las otras redes lo hacen en
        `recorrer()`.
        """
        esperado = nombre_de_seccion(foro.external_id_f)
        if foro.name_f != esperado:
            crud.renombrar_foro(self._corrida.session, foro.id_f, esperado)
            self._corrida.log.info("foro_renombrado", de=foro.name_f,
                                   a=esperado)

    def foro_de(self, seccion: str) -> int:
        """El `id_f` de una sección, dándola de alta si es nueva.

        El portal inventa secciones —entre 2019 y 2026 aparecieron seis—, y
        crearlas sola es lo único que no pierde esos artículos.
        """
        id_f = self._foros.get(seccion)
        if id_f is None:
            foro = crud.crear_foro(self._corrida.session, self._id_sm, seccion,
                                   nombre_de_seccion(seccion))
            self._corrida.session.commit()
            id_f = self._foros[seccion] = foro.id_f
            self._corrida.stats["foros"] += 1
            self._corrida.log.info("seccion_nueva", seccion=seccion, id_f=id_f)
        self._con_hilos.add(id_f)
        return id_f

    def sus_foros(self):
        return sorted(self._foros.items())

    def foros_vacios(self):
        """Los que no tienen un solo hilo, ni de antes ni de esta corrida.

        Casi siempre es un `external_id_f` mal escrito, que no matchea nunca.
        Una sección real sin artículos comentados también cae acá.
        """
        return [(s, i) for s, i in self.sus_foros() if i not in self._con_hilos]

    def todo_ubicado(self) -> bool:
        """Si ningún artículo se salteó por no resolver su sección.

        Uno salteado puede tener mensajes, y marcar completa la sección lo
        dejaría afuera para siempre.
        """
        return self._sin_ficha == 0

    def articulos(self):
        """`(hilo, id_f, id_t, marca, revisión)` de cada artículo comentado del
        año, en un solo paseo por los ids.

        Los que ya están en la base no pagan la ficha: sección y título no
        cambian el corpus y ya se pidieron una vez.
        """
        desde, hasta = self._rango()
        for arranque in range(desde, hasta, LOTE):
            self._cache.clear()   # el lote anterior ya se resolvió entero
            ucs = list(range(arranque, min(arranque + LOTE, hasta)))
            paginas = self._cli.sondear(ucs)

            fallados = [uc for uc, p in zip(ucs, paginas)
                        if isinstance(p, dict) and "_error" in p]
            if fallados:
                # Un id que no contesta puede tener comentarios: darlo por vacío
                # perdería mensajes sin que se note.
                self._corrida.log.warning("sonda_cortada", desde=fallados[0],
                                          cantidad=len(fallados))
                self._corrida.pedir_corte(
                    base.RecolectorInterrumpido(
                        f"la sonda falló en {len(fallados)} ids desde {fallados[0]}"))
                return

            vivos = [(uc, p) for uc, p in zip(ucs, paginas)
                     if isinstance(p, dict) and p.get("coms")]
            nuevos = [uc for uc, _ in vivos if str(uc) not in self._conocidos]
            fichas = self._cli.fichas(nuevos) if nuevos else {}

            for uc, pagina in vivos:
                clave = str(uc)
                self._cache[clave] = pagina
                hilo = base.Hilo(external_id=clave, nombre=f"uc{uc}",
                                 fecha=None,   # son 82 KB por artículo
                                 revision=self._revision(pagina))

                if clave in self._conocidos:
                    yield (hilo, *self._conocidos[clave])
                    continue

                seccion, titulo = fichas.get(uc, (None, None))
                if seccion is None:
                    # Sin sección no hay foro donde ponerlo; queda para la
                    # corrida siguiente.
                    self._sin_ficha += 1
                    self._corrida.log.warning("articulo_sin_seccion", uc=uc)
                    continue
                if titulo is None:
                    self._sin_titulo += 1
                yield (hilo._replace(nombre=titulo or f"uc{uc}"),
                       self.foro_de(seccion), None, None, None)

            if self._corrida.vencido():
                self._corrida.pedir_corte(
                    base.PlazoVencido("venció la franja recorriendo el año"))
                return

    @staticmethod
    def _revision(pagina: dict) -> str:
        """`cantComs:mayor id de la página 1`.

        El conteo solo no se mueve si borran uno y agregan otro; la fecha no
        sirve porque `order=F` no sale estrictamente ordenado. El id sólo sube,
        así que un comentario nuevo mueve el par. Una edición no, como en las
        otras redes.
        """
        ids = [c.get("id") for c in pagina.get("coms") or []
               if isinstance(c.get("id"), int)]
        return f"{pagina.get('cantComs')}:{max(ids) if ids else ''}"

    def mensajes(self, hilo: base.Hilo, ventana: tuple[datetime, datetime]):
        """Los comentarios del artículo que caen en la ventana.

        La página 1 la trajo la sonda. Si el comentario más nuevo es anterior a
        la ventana no se pide nada más.
        """
        inicio, _fin = ventana
        pagina = self._cache.pop(hilo.external_id, None)
        if pagina is None:
            # No debería pasar. Si pasa, se rehace el hilo entero antes que
            # inventar que está completo.
            try:
                pagina = self._cli.pagina(int(hilo.external_id), 1)
            except (ErrorDeFuente, ValueError) as e:
                self._corrida.log.warning("hilo_sin_pagina", hilo=hilo.external_id,
                                          error=str(e))
                return [], False
            if not (isinstance(pagina, dict) and pagina.get("coms")):
                return [], True

        nuevo = momento(pagina["coms"][0].get("date", ""))
        if nuevo is not None and nuevo < inicio:
            self._sin_abrir += 1
            return [], True

        paginas = [pagina]
        completo = True
        total = pagina.get("cantPag") or 1
        if total > 1:
            resto = self._cli.resto(int(hilo.external_id), total)
            faltan = sum(1 for p in resto if p is None)
            if faltan:
                # Dentro del rango que el hilo declaró, una página que no llega
                # no es el final: es que algo cambió abajo.
                self._paginas_faltantes += faltan
                self._corrida.log.warning("paginas_faltantes",
                                          hilo=hilo.external_id, cantidad=faltan)
                completo = False
            paginas.extend(p for p in resto if p is not None)

        return self._cosechar(paginas), completo

    def _cosechar(self, paginas: list[dict]) -> list[base.Mensaje]:
        """Los comentarios de todas las páginas, sin repetir y sin vacíos.

        Se deduplica por id y **nunca por texto**: dos personas pueden escribir
        lo mismo en el mismo segundo. Hace falta porque el endpoint pagina sobre
        una lista que se mueve.
        """
        vistos: set[int] = set()
        mensajes: list[base.Mensaje] = []
        for pagina in paginas:
            for com in pagina.get("coms") or []:
                ident = com.get("id")
                # Sin id no hay con qué deduplicar; entra y decide el `Counter`
                # de `insertar_mensajes`.
                if isinstance(ident, int):
                    if ident in vistos:
                        self._repetidos += 1
                        continue
                    vistos.add(ident)

                fecha = momento(com.get("date", ""))
                if fecha is None:
                    self._sin_fecha += 1
                    continue
                texto = limpiar(com.get("txt", ""))
                if not texto:
                    self._vacios += 1
                    continue
                mensajes.append((texto, fecha))
        return mensajes


def recorrer_por_seccion(corrida: base.Corrida, id_sm: int,
                         adaptador: AdaptadorMvdPortal) -> None:
    """Un solo paseo por los ids del año, guardando cada artículo en su sección.

    Los foros se cierran todos juntos al final y sólo si la caminata llegó
    entera: hasta entonces ninguna sección está cubierta.
    """
    adaptador.preparar(id_sm)
    limpio = True

    for hilo, id_f, id_t, marca, guardada in adaptador.articulos():
        corrida.controlar_plazo()
        corrida.stats["hilos_vistos"] += 1

        if id_t is None:
            id_t = crud.crear_hilo(corrida.session, id_f, hilo.external_id,
                                   hilo.nombre, hilo.fecha)
            corrida.session.commit()
        elif corrida.al_dia(marca, guardada, hilo.revision):
            corrida.stats["hilos_salteados"] += 1
            continue

        mensajes, completo = adaptador.mensajes(hilo, corrida.ventana)
        limpio = limpio and completo
        corrida.guardar(id_t, mensajes, completo, hilo.revision,
                        hilo=hilo.nombre[:60])

        # Recién ahora: lo que se alcanzó a bajar ya está commiteado.
        if corrida.corte is not None:
            raise corrida.corte

    corrida.controlar_plazo()
    for seccion, id_f in adaptador.foros_vacios():
        corrida.log.warning("foro_sin_articulos", foro=seccion, id_f=id_f)

    limpio = limpio and adaptador.todo_ubicado()
    for seccion, id_f in adaptador.sus_foros():
        corrida.cerrar_foro(id_f, limpio, foro=seccion)


def ejecutar(session, id_sm: int, log, plazo: datetime | None = None) -> None:
    """Punto de entrada que llama el orquestador.

    Sin cuota que se agote, lo normal es cerrar en FINISHED. Un INTERRUPTED
    significa que la franja no alcanzó; el reset de las 00:30 lo devuelve a
    READY y al día siguiente sigue, salteando por revisión lo que ya bajó.
    """
    def armar(corrida: base.Corrida) -> AdaptadorMvdPortal:
        return AdaptadorMvdPortal(ClienteMvdPortal(), corrida)

    base.correr(session, id_sm, log, plazo, armar, caminar=recorrer_por_seccion)
