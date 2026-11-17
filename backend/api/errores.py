"""Qué contesta un endpoint de escritura cuando algo falla."""

from fastapi import HTTPException


class errores_http:
    """Deshace la transacción y traduce la excepción a una respuesta HTTP.

        with errores_http(db, {LookupError: 404, ValueError: 409}):
            crud.borrar_foro(db, id_f)
            db.commit()
            return {"mensaje": "Foro eliminado"}

    El `commit` lo hace el endpoint, adentro del bloque: así lo que se arma
    después de confirmar (la respuesta) también queda cubierto.

    Si el bloque falla con una `Exception`, primero hace `db.rollback()` y después:

    - `codigos`: la primera clase de la tabla a la que pertenezca la excepción
      decide el código. El detalle es `str(e)`.
    - `pasa_http`: un `HTTPException` levantado adentro del bloque sale tal cual.
      Sin esto se trata como cualquier otra excepción, y sale con el código de
      `otros` y el detalle aplanado a texto.
    - `otros`: el código para lo que no está en la tabla (400). Con None, esa
      excepción sigue de largo y FastAPI contesta 500.
    - `detalle`: cómo se arma el detalle de `otros`, si no es `str(e)`.

    Lo que no es `Exception` (una interrupción del proceso) pasa sin tocar nada.
    """

    def __init__(self, db, codigos=None, *, pasa_http=False, otros=400, detalle=str):
        self.db = db
        self.codigos = codigos or {}
        self.pasa_http = pasa_http
        self.otros = otros
        self.detalle = detalle

    def __enter__(self):
        return self

    def __exit__(self, tipo, e, traza):
        if e is None or not isinstance(e, Exception):
            return False
        self.db.rollback()
        if self.pasa_http and isinstance(e, HTTPException):
            return False
        for clase, codigo in self.codigos.items():
            if isinstance(e, clase):
                raise HTTPException(status_code=codigo, detail=str(e))
        if self.otros is None:
            return False
        raise HTTPException(status_code=self.otros, detail=self.detalle(e))
