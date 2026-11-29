"""Revisión a mano de un video que el freno dejó sin tocar.

Relee el video entero, muestra qué cambiaría en la base y lo aplica sólo si se
confirma, sin freno. El `id_t` sale del evento `hilo_frenado` del log de la
corrida. Corre en el contenedor del orquestador de recolección, que es el que tiene
la key y el cliente de la API:

    docker compose run --rm collection_orchestrator python -m lib.collectors.youtube.revisar 1234

Con el orquestador levantado, `exec` en vez de `run --rm` hace lo mismo.

Gasta cuota como cualquier lectura: una unidad por cada página de comentarios.
Lo que se muestra es la reconciliación hecha de verdad dentro de una
transacción, que se deshace si no se confirma; mientras se espera la respuesta,
el hilo queda tomado.
"""

import argparse
import sys
from datetime import datetime

from ...db_manager import crud
from ...db_manager.database import SessionLocal, check_connection
from ...db_manager.models import Forum, Message, SocialMedia, Thread
from .. import lang_detect
from .adaptador import RED
from .cliente import ClienteYouTube, CuotaSinKeys, leer_keys

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

# Cuántos de los mensajes a borrar se muestran para decidir.
MUESTRA = 5


class _Log:
    """Lo que el cliente necesita para avisar de reintentos y errores."""

    def info(self, evento, **kw):
        print(f"  · {evento} {kw}")

    warning = info


def _corto(texto: str, largo: int = 80) -> str:
    texto = " ".join(texto.split())
    return texto if len(texto) <= largo else texto[:largo - 1] + "…"


def revisar(id_t: int) -> int:
    """Devuelve el código de salida: 0 si se aplicó o no hacía falta nada."""
    check_connection()

    with SessionLocal() as session:
        hilo = (
            session.query(Thread, SocialMedia.id_sm, SocialMedia.name_sm)
            .join(Forum, Forum.id_f == Thread.id_f)
            .join(SocialMedia, SocialMedia.id_sm == Forum.id_sm)
            .filter(Thread.id_t == id_t)
            .one_or_none()
        )
        if hilo is None:
            print(f"No existe el hilo {id_t}.")
            return 1
        thread, id_sm, red = hilo
        # La misma normalización que usa `registro.obtener` para despachar.
        if red.strip().lower() != RED:
            print(f"El hilo {id_t} es de {red}, no de YouTube.")
            return 1

        rango = crud.rango_recolectado(session, id_sm)
        print(f"Hilo {id_t}: {thread.name_t}")
        print(f"Video {thread.external_id_t}, de {rango[0]:%Y-%m-%d} a {rango[1]:%Y-%m-%d}")
        print("Leyendo de YouTube...")

        try:
            cliente = ClienteYouTube(leer_keys(), _Log())
            lectura = cliente.comentarios(thread.external_id_t, rango)
        except CuotaSinKeys as e:
            print(f"Sin cuota: {e}. No se cambió nada.")
            return 1
        print(f"Cuota usada: {cliente.usada} unidades.")

        if not lectura.completo:
            print("La lectura no terminó bien. No se cambió nada; el hilo sigue "
                  "pendiente para la próxima corrida.")
            return 1

        antes = {f.id_m: f.message_m for f in
                 session.query(Message.id_m, Message.message_m)
                 .filter(Message.id_t == id_t,
                         Message.date_m >= rango[0], Message.date_m < rango[1])}
        r = crud.reconciliar_mensajes(session, id_t, lectura.mensajes, rango,
                                      idioma_de=lang_detect.detectar, forzar=True)
        session.flush()
        despues = {i for (i,) in session.query(Message.id_m)
                   .filter(Message.id_t == id_t)}
        borrados = [antes[i] for i in sorted(antes) if i not in despues]

        print()
        print(f"YouTube devolvió:  {len(lectura.mensajes)} ({lectura.final})")
        print(f"Guardados antes:   {r.guardados}")
        print(f"Se insertarían:    {r.insertados}")
        print(f"Se borrarían:      {r.borrados}")
        for texto in borrados[:MUESTRA]:
            print(f"   - {_corto(texto)}")
        if len(borrados) > MUESTRA:
            print(f"   ... y {len(borrados) - MUESTRA} más")

        if not (r.insertados or r.borrados):
            crud.marcar_hilo_completo(session, id_t, datetime.now(),
                                      thread.external_rev_t)
            session.commit()
            print("\nNo hay nada que cambiar. El hilo quedó marcado como leído.")
            return 0

        respuesta = input("\n¿Aplicar? [s/N]: ").strip().lower()
        if respuesta != "s":
            session.rollback()
            print("Cancelado. No se cambió nada; el hilo sigue pendiente.")
            return 0

        crud.marcar_hilo_completo(session, id_t, datetime.now(),
                                  thread.external_rev_t)
        session.commit()
        print("Aplicado. El hilo quedó marcado como leído.")
        return 0


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Revisa a mano un video de YouTube que el freno dejó sin tocar.")
    parser.add_argument("id_t", type=int, help="el id_t del evento hilo_frenado")
    raise SystemExit(revisar(parser.parse_args().id_t))


if __name__ == "__main__":
    main()
