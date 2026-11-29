"""La comparación contra referencias (`tests/contratos.py`) y la superficie de `crud`.

Lo primero prueba la herramienta: si `diferencias_de_forma` dejara pasar un campo
que cambió de tipo, las referencias de la API no avisarían nada. Lo segundo fija
qué ofrece `crud` hacia afuera: cada función con su firma, cada constante con su
valor, y que todo lo que el resto del backend le pide siga estando.
"""

import inspect
import re
from pathlib import Path

import pytest

from contratos import ADEMAS, POR_ID, comparar_valor, diferencias_de_forma, diferencias_de_valor, forma

BACKEND = Path(__file__).resolve().parents[2]


# ── La forma de un valor ─────────────────────────────────────────────────────

def test_la_forma_guarda_claves_y_tipos_sin_los_valores():
    assert forma({"id": 3, "nombre": "x", "activo": True, "peso": 0.5, "fecha": None, "hijos": []}) == {
        "id": "número", "nombre": "texto", "activo": "booleano", "peso": "número", "fecha": "null", "hijos": []}


def test_una_lista_tiene_la_forma_que_describe_a_todos_sus_elementos():
    filas = [{"id": 1, "fecha": None}, {"id": 2, "fecha": "2019", "extra": True}]
    assert forma(filas) == [{"id": "número", "fecha": "null|texto", "extra": "booleano"}]
    assert forma([1, "a", None]) == ["null|número|texto"]


def test_un_diccionario_indexado_por_id_es_un_mapa():
    assert forma({"12": {"n": 1}, "13": {"n": 2}, "-1": {"n": 0}}) == {POR_ID: {"n": "número"}}
    # Con una sola clave que no sea un número, es un objeto común.
    assert forma({"12": 1, "total": 2}) == {"12": "número", "total": "número"}


def test_las_claves_opacas_no_se_abren():
    valor = {"params_r": {"lo": "que", "sea": 1}, "otros": [{"params_r": None}]}
    assert forma(valor, frozenset({"params_r"})) == {"params_r": "objeto", "otros": [{"params_r": "null"}]}


def test_un_campo_que_es_objeto_o_null_guarda_las_dos_cosas():
    assert forma([{"run": {"id": 1}}, {"run": None}]) == [{"run": {"id": "número", ADEMAS: "null"}}]


@pytest.mark.parametrize("antes, ahora", [
    ({"id": 1, "nombre": "x"}, {"id": 2, "nombre": "otro"}),            # otros valores
    ({"fecha": "2019"}, {"fecha": None}),                               # ahora viene en null
    ({"fecha": None}, {"fecha": "2019"}),                               # y al revés
    ({"hijos": [{"id": 1}]}, {"hijos": []}),                            # una lista vacía
    ({"hijos": []}, {"hijos": [{"id": 1}]}),
    ({"run": {"id": 1}}, {"run": None}),
    ({"por_id": {"1": {"n": 1}}}, {"por_id": {"7": {"n": 9}, "8": {"n": 3}}}),
    ([{"id": 1, "fecha": None}, {"id": 2, "fecha": "x"}], [{"id": 3, "fecha": "y"}]),
])
def test_lo_que_no_es_un_cambio_de_forma(antes, ahora):
    assert diferencias_de_forma(forma(antes), forma(ahora)) == []


@pytest.mark.parametrize("antes, ahora, diferencia", [
    ({"id": 1}, {"id": "1"}, ".id: era número y es texto"),
    ({"id": 1, "nombre": "x"}, {"id": 1}, ".nombre: ya no está"),
    ({"id": 1}, {"id": 1, "nombre": "x"}, ".nombre: es nueva"),
    ({"nombre": "x"}, {"name": "x"}, ".name: es nueva"),
    ({"ok": True}, {"ok": 1}, ".ok: era booleano y es número"),
    ({"filas": [{"n": 1}]}, {"filas": [{"n": "1"}]}, ".filas[].n: era número y es texto"),
    ({"filas": [{"n": 1}]}, {"filas": {"n": 1}}, ".filas: era lista y es objeto"),
    ({"run": {"id": 1}}, {"run": "1"}, ".run: era objeto y es texto"),
    ({"por_id": {"1": {"n": 1}}}, {"por_id": {"1": {"n": "1"}}}, f".por_id.{POR_ID}.n: era número y es texto"),
    ({"por_id": {"1": 1}}, {"por_id": {"total": 1}}, ".por_id.total: es nueva"),
])
def test_lo_que_si_es_un_cambio_de_forma(antes, ahora, diferencia):
    assert diferencia in diferencias_de_forma(forma(antes), forma(ahora))


def test_las_diferencias_de_valor_dicen_donde():
    antes = {"total": 3, "filas": [{"id": 1, "n": 2}, {"id": 2, "n": 5}], "viejo": 1}
    ahora = {"total": 3, "filas": [{"id": 1, "n": 2}, {"id": 2, "n": 6}], "nuevo": 1}
    assert diferencias_de_valor(antes, ahora) == [
        ".filas[1].n: era 5 y es 6", ".nuevo: es nueva", ".viejo: ya no está"]
    assert diferencias_de_valor([1, 2], [1, 2, 3]) == [": tenía 2 elementos y tiene 3"]
    # 1 y 1.0, o 1 y True, no son lo mismo en una respuesta.
    assert diferencias_de_valor({"n": 1}, {"n": 1.0}) == [".n: era 1 y es 1.0"]
    assert diferencias_de_valor({"n": 1}, {"n": True}) == [".n: era 1 y es True"]
    assert diferencias_de_valor(antes, antes) == []


# ── La superficie de crud ────────────────────────────────────────────────────

def _es_de_crud(objeto) -> bool:
    # `hilos_compartidos` cuenta: `crud.topic_shared_threads` es un alias de su función.
    return getattr(objeto, "__module__", "").startswith(
        ("lib.db_manager.crud", "lib.db_manager.hilos_compartidos"))


def _superficie():
    """Lo que `crud` define: funciones con su firma, clases con sus bases y campos, y
    constantes con su valor. Lo que sólo importa de otro lado (sqlalchemy, los
    modelos) no entra: no es suyo."""
    from lib.db_manager import crud

    superficie = {}
    for nombre, objeto in sorted(vars(crud).items()):
        if nombre.startswith("__") or inspect.ismodule(objeto):
            continue
        if inspect.isfunction(objeto):
            if _es_de_crud(objeto):
                superficie[nombre] = {"tipo": "función", "firma": str(inspect.signature(objeto))}
        elif inspect.isclass(objeto):
            if _es_de_crud(objeto):
                superficie[nombre] = {"tipo": "clase", "bases": [b.__name__ for b in objeto.__bases__],
                                      "campos": list(getattr(objeto, "_fields", ()))}
        elif not callable(objeto) and not _es_de_crud(type(objeto)):
            superficie[nombre] = {"tipo": "constante", "valor": repr(objeto)}
    return superficie


@pytest.mark.referencias
def test_la_superficie_de_crud_no_cambio():
    comparar_valor("superficie_de_crud", _superficie())


def test_todo_lo_que_el_backend_le_pide_a_crud_existe():
    """Cada `crud.<algo>` escrito en el backend o en sus tests, incluidos los nombres
    privados y lo que `crud` importa de otro lado (`crud.random`): si al reordenar
    `crud` alguno deja de estar, falla acá y no en producción."""
    from lib.db_manager import crud

    uso = re.compile(r"(?<![\w.])crud\.([A-Za-z_]\w*)")
    pedidos: dict[str, str] = {}
    for carpeta in ("api", "lib", "orchestrators", "tests"):
        for archivo in (BACKEND / carpeta).rglob("*.py"):
            partes = archivo.relative_to(BACKEND).parts
            if ".venv" in partes or "alembic" in partes or "site-packages" in partes:
                continue
            if archivo.name == "crud.py" or "crud" in partes[:-1] and partes[1:3] == ("db_manager", "crud"):
                continue
            for nombre in uso.findall(archivo.read_text(encoding="utf-8")):
                if nombre != "py":          # `crud.py`, nombrado en un comentario
                    pedidos.setdefault(nombre, "/".join(partes))
    assert len(pedidos) > 100, "el recorrido no encontró los usos de crud"
    faltan = {nombre: donde for nombre, donde in pedidos.items() if not hasattr(crud, nombre)}
    assert not faltan, f"El backend usa nombres que crud no tiene: {faltan}"
