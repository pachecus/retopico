"""Mensajes: conteo, muestreo, exportación y estadísticas."""

from datetime import date
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from lib.db_manager import crud

from alcance import _generar_csv_mensajes
from dependencias import get_db
from validaciones import _validar_filtros_mensajes

router = APIRouter()


@router.get("/mensajes/idiomas")
def listar_idiomas(db: Session = Depends(get_db)):
    """Códigos de idioma detectados en el corpus, para armar el filtro.

    Sólo los códigos: la cantidad por idioma la da
    `/mensajes/estadisticas/por-idioma`, y contar acá sería recorrer el índice
    entero cada vez que se abre un desplegable.
    """
    return {
        "idiomas": crud.listar_idiomas_detectados(db),
        # El valor con el que se pide "los que todavía no pasaron por la
        # detección". Viaja en la respuesta y no hardcodeado en el frontend
        # para que haya un solo lugar donde cambiarlo.
        "sin_detectar": crud.IDIOMA_SIN_DETECTAR,
    }


@router.get("/mensajes/conteo")
def contar_mensajes(
    fecha_inicio: Optional[date] = None,
    fecha_fin: Optional[date] = None,
    id_sm: Optional[int] = None,
    id_ss: Optional[int] = None,
    idiomas: Optional[list[str]] = Query(default=None),
    prob_min: Optional[float] = None,
    prob_max: Optional[float] = None,
    foros: Optional[list[int]] = Query(default=None),
    db: Session = Depends(get_db),
):
    """
    Cantidad de mensajes que cumplen el filtro de fecha y/o red social.
    Pensado para que el frontend muestre "hay N mensajes disponibles" antes
    de que el usuario dispare el muestreo, así puede ajustar el rango o la
    cantidad con esa información a la vista.

    Acepta exactamente los mismos filtros que `/mensajes/muestreo` —snapshot,
    idiomas, rango de probabilidad— porque su razón de ser es anticipar cuántos
    mensajes va a devolver ese muestreo. Si aceptara menos, el número mostrado
    sería el de otro universo.

    `foros` es el filtro de fuentes de un run (`id_f` incluidos), repetido para
    pedir varios (`?foros=3&foros=4`). Está acá y no en el muestreo porque este
    conteo también anticipa cuántos mensajes va a tener una tarea al encolarla.
    Sin el parámetro, todos los foros.
    """
    _validar_filtros_mensajes(fecha_inicio, fecha_fin, prob_min, prob_max)
    total = crud.contar_mensajes_filtrados(
        db, fecha_inicio, fecha_fin, id_sm, id_ss, idiomas, prob_min, prob_max,
        foros=foros,
    )
    return {"cantidad": total}


@router.get("/mensajes/muestreo")
def muestreo_mensajes(
    fecha_inicio: Optional[date] = None,
    fecha_fin: Optional[date] = None,
    id_sm: Optional[int] = None,
    id_ss: Optional[int] = None,
    cantidad: int = 50,
    idiomas: Optional[list[str]] = Query(default=None),
    prob_min: Optional[float] = None,
    prob_max: Optional[float] = None,
    db: Session = Depends(get_db),
):
    """
    Muestra aleatoria de mensajes filtrada por rango de fechas, red social,
    snapshot, idioma(s) detectado(s) y confianza de esa detección.
    `cantidad` acotada a [1, 500] para no castigar la base con muestreos gigantes.

    `idiomas` se repite para pedir varios (`?idiomas=es&idiomas=pt`). El valor
    especial que devuelve `/mensajes/idiomas` en `sin_detectar` trae los que
    todavía no pasaron por la detección.

    Ojo con combinar ese valor especial con `prob_min`/`prob_max`: un mensaje
    sin idioma tampoco tiene probabilidad, y una probabilidad NULL no entra en
    ningún rango, así que la combinación devuelve cero filas. Es correcto, pero
    conviene avisarlo en la UI.

    Cada fila incluye `idioma` y `probabilidad` aunque no se haya filtrado por
    ellos: es lo que permite leer la muestra y juzgar la detección sin ir a
    consultar mensaje por mensaje.
    """
    if cantidad < 1 or cantidad > 500:
        raise HTTPException(status_code=400, detail="cantidad debe estar entre 1 y 500")
    _validar_filtros_mensajes(fecha_inicio, fecha_fin, prob_min, prob_max)
    filas = crud.muestrear_mensajes(
        db, fecha_inicio, fecha_fin, id_sm, cantidad, id_ss, idiomas, prob_min, prob_max
    )
    return [row._asdict() for row in filas]


@router.get("/mensajes/exportar")
def exportar_mensajes(
    fecha_inicio: Optional[date] = None,
    fecha_fin: Optional[date] = None,
    id_sm: Optional[int] = None,
    id_ss: Optional[int] = None,
    idiomas: Optional[list[str]] = Query(default=None),
    prob_min: Optional[float] = None,
    prob_max: Optional[float] = None,
    db: Session = Depends(get_db),
):
    """
    Exporta a CSV el universo COMPLETO de mensajes que cumplen el filtro de
    fecha, red social, snapshot, idioma(s) y/o rango de confianza — sin el
    límite de cantidad que tiene `/mensajes/muestreo`. Ver
    `_generar_csv_mensajes` para el detalle del streaming.

    `idiomas` se repite para pedir varios (`?idiomas=es&idiomas=pt`), igual
    que en `/mensajes/muestreo` y `/mensajes/conteo`.
    """
    if fecha_inicio and fecha_fin and fecha_inicio > fecha_fin:
        raise HTTPException(status_code=400, detail="fecha_inicio no puede ser posterior a fecha_fin")
    _validar_filtros_mensajes(fecha_inicio, fecha_fin, prob_min, prob_max)

    nombre_archivo = "mensajes_exportados.csv"
    return StreamingResponse(
        _generar_csv_mensajes(fecha_inicio, fecha_fin, id_sm, id_ss, idiomas, prob_min, prob_max),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{nombre_archivo}"'},
    )


@router.get("/mensajes/estadisticas/por-anio")
def estadisticas_mensajes_por_anio(
    id_sm: Optional[int] = None,
    fecha_inicio: Optional[date] = None,
    fecha_fin: Optional[date] = None,
    db: Session = Depends(get_db),
):
    """Cantidad de mensajes por año, opcionalmente filtrado por red social y/o franja de fechas."""
    if fecha_inicio and fecha_fin and fecha_inicio > fecha_fin:
        raise HTTPException(status_code=400, detail="fecha_inicio no puede ser posterior a fecha_fin")
    filas = crud.estadisticas_mensajes_por_anio(db, id_sm, fecha_inicio, fecha_fin)
    return [{"anio": int(row.anio), "cantidad": row.cantidad} for row in filas]


@router.get("/mensajes/estadisticas/por-red-social")
def estadisticas_mensajes_por_red_social(
    fecha_inicio: Optional[date] = None,
    fecha_fin: Optional[date] = None,
    db: Session = Depends(get_db),
):
    """Cantidad de mensajes por red social, opcionalmente acotada a una franja de fechas."""
    if fecha_inicio and fecha_fin and fecha_inicio > fecha_fin:
        raise HTTPException(status_code=400, detail="fecha_inicio no puede ser posterior a fecha_fin")
    filas = crud.estadisticas_mensajes_por_red_social(db, fecha_inicio, fecha_fin)
    return [row._asdict() for row in filas]


@router.get("/mensajes/estadisticas/por-foro")
def estadisticas_mensajes_por_foro(
    id_sm: int,
    fecha_inicio: Optional[date] = None,
    fecha_fin: Optional[date] = None,
    db: Session = Depends(get_db),
):
    """
    Cantidad de mensajes por foro dentro de una red social puntual,
    opcionalmente acotada a una franja de fechas. Es el "nivel de abajo" del
    gráfico de torta por red social: al elegir una red social específica,
    el frontend usa este endpoint para mostrar cómo se reparten sus
    mensajes entre sus distintos foros.
    """
    if fecha_inicio and fecha_fin and fecha_inicio > fecha_fin:
        raise HTTPException(status_code=400, detail="fecha_inicio no puede ser posterior a fecha_fin")
    filas = crud.estadisticas_mensajes_por_foro(db, id_sm, fecha_inicio, fecha_fin)
    return [row._asdict() for row in filas]


@router.get("/mensajes/estadisticas/distribucion-probabilidad")
def distribucion_probabilidad_idioma(
    id_sm: Optional[int] = None,
    fecha_inicio: Optional[date] = None,
    fecha_fin: Optional[date] = None,
    idiomas: Optional[list[str]] = Query(default=None),
    prob_min: Optional[float] = None,
    prob_max: Optional[float] = None,
    db: Session = Depends(get_db),
):
    """Cuántos mensajes hay en cada tramo de confianza de la detección.

    El promedio por idioma esconde la forma del reparto: 0,85 puede ser todo
    junto en 0,85 o mitad en 0,99 y mitad en 0,6, y esas dos situaciones piden
    umbrales distintos. Este endpoint devuelve el histograma para poder verlo.

    Cada fila trae:
    - `tramo`: el índice del bin que devuelve la base (0 = [0,0-0,1) … 9 =
      [0,9-1,0]; -1 = con idioma pero sin confianza guardada).
    - `desde` / `hasta`: los bordes ya calculados, en None para el tramo -1.
    - `etiqueta`: el texto listo para mostrar, para que cada cliente no arme
      el suyo y terminen distintos.
    - `cantidad` y `porcentaje` sobre el total del filtro.
    - `acumulado_desde`: cuántos mensajes hay en este tramo y en todos los de
      más confianza. Es la columna que responde la pregunta que motiva la
      tabla: "si corto en 0,7, ¿con cuántos mensajes me quedo?". Los que no
      tienen confianza guardada quedan afuera de este acumulado: no se puede
      afirmar que estén por encima de ningún corte.
    """
    _validar_filtros_mensajes(fecha_inicio, fecha_fin, prob_min, prob_max)
    filas = crud.distribucion_probabilidad_idioma(
        db, id_sm, fecha_inicio, fecha_fin, idiomas, prob_min, prob_max
    )

    bins = crud.BINS_PROBABILIDAD
    ancho = 1 / bins
    # `count` vuelve como Decimal cuando hay SUM de por medio (el camino con
    # filtro de red social): se normaliza a int acá, igual que en el resto de
    # las estadísticas.
    conteos = {int(row.tramo): int(row.cantidad) for row in filas}
    total = sum(conteos.values())

    salida = []
    # De mayor a menor confianza: así el acumulado se calcula de una pasada, y
    # además es el orden en el que se lee ("de 0,9 para arriba tengo X").
    acumulado = 0
    for tramo in range(bins - 1, -1, -1):
        cantidad = conteos.get(tramo, 0)
        acumulado += cantidad
        desde = round(tramo * ancho, 2)
        hasta = round((tramo + 1) * ancho, 2)
        salida.append({
            "tramo": tramo,
            "desde": desde,
            "hasta": hasta,
            # El último tramo cierra en 1,00 inclusive; los demás son abiertos
            # a la derecha. Se nota en la etiqueta para que no parezca que el
            # 1,00 se perdió en el camino.
            "etiqueta": f"{desde:.2f} – {hasta:.2f}" + ("" if tramo < bins - 1 else " (incl.)"),
            "cantidad": cantidad,
            "porcentaje": (100 * cantidad / total) if total else 0.0,
            "acumulado_desde": acumulado,
        })

    sin_probabilidad = conteos.get(crud.TRAMO_SIN_PROBABILIDAD, 0)
    if sin_probabilidad:
        salida.append({
            "tramo": crud.TRAMO_SIN_PROBABILIDAD,
            "desde": None,
            "hasta": None,
            "etiqueta": "sin confianza guardada",
            "cantidad": sin_probabilidad,
            "porcentaje": (100 * sin_probabilidad / total) if total else 0.0,
            "acumulado_desde": None,
        })

    return {"total": total, "tramos": salida}


@router.get("/mensajes/estadisticas/por-idioma")
def estadisticas_mensajes_por_idioma(
    id_sm: Optional[int] = None,
    fecha_inicio: Optional[date] = None,
    fecha_fin: Optional[date] = None,
    idiomas: Optional[list[str]] = Query(default=None),
    prob_min: Optional[float] = None,
    prob_max: Optional[float] = None,
    db: Session = Depends(get_db),
):
    """Cantidad de mensajes por idioma detectado, opcionalmente filtrado
    por red social, franja de fechas, idioma(s) y rango de confianza.

    Los mensajes sin idioma detectado todavía (`language_m IS NULL`) no
    aparecen: no son un idioma, son trabajo pendiente de `detectLanguage.py`.
    Por lo mismo, el valor especial `sin_detectar` no tiene sentido acá: si es
    lo único que se pide, la respuesta es una lista vacía.

    Con `prob_min`/`prob_max` puestos, la `cantidad` de cada idioma es la de ese
    rango de confianza, y el promedio que la acompaña también.
    """
    _validar_filtros_mensajes(fecha_inicio, fecha_fin, prob_min, prob_max)
    filas = crud.estadisticas_mensajes_por_idioma(
        db, id_sm, fecha_inicio, fecha_fin, idiomas, prob_min, prob_max
    )
    # `count` y `avg` de MariaDB vuelven como Decimal: se convierten acá para
    # que el JSON tenga números y no strings, y el frontend no tenga que
    # adivinar el tipo.
    return [
        {
            "idioma": row.idioma,
            "cantidad": int(row.cantidad),
            "probabilidad_promedio": (
                float(row.probabilidad_promedio)
                if row.probabilidad_promedio is not None
                else None
            ),
        }
        for row in filas
    ]
