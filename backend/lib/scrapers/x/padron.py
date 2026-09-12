"""
El padrón de una ventana: a quiénes se les va a bajar los tweets ese año.

X no tiene contenedores —no hay un subreddit ni un canal al que pertenecer— así
que la población hay que construirla. Se descubre gente respondiéndole a un
puñado de cuentas uruguayas conocidas, se filtra por la ubicación que declara su
perfil, y del resultado **se sortea una muestra**.

El sorteo no es un recorte por cansancio: es lo que hace que el trabajo de una
ventana sea finito y que el corpus sea describible en una frase. Bajar a todos
los uruguayos no termina nunca; bajar una muestra aleatoria de 300 termina en
días y se puede defender.

Nada de acá habla con X. `cliente_sesion.py` descubre, esto reparte y sortea.
"""

import json
import random
from pathlib import Path

from .cliente import SIN_ESPECIFICAR, Usuario

RAIZ = Path(__file__).resolve().parent / "padrones"

# Cuánta gente se recolecta por ventana. Es la perilla que cambia calendario por
# tamaño de corpus: el costo sale de `365 x (N / POR_CONSULTA) x paginas`, así
# que las noches crecen derecho con N.
CUPO = 300

# Piso por departamento, para que los chicos no queden vacíos. Vale 20 y no 10
# porque una consulta lleva 20 cuentas: un departamento con 5 personas gasta la
# consulta entera igual que uno con 20, así que bajar el piso no ahorra nada y
# sí trae menos gente.
PISO = 20

# La semilla del sorteo. **Fija y anotada a propósito**: un sorteo sin semilla
# registrada no es reproducible, y un corpus que nadie puede rehacer no se
# puede auditar. Cambiarla cambia el corpus, así que no se toca sin querer.
SEMILLA = 2019


def _cupos(candidatos: dict[str, list], cupo: int, piso: int) -> dict[str, int]:
    """Cuánta gente le toca a cada departamento.

    Proporcional a lo que cada uno aportó, con un piso. El piso se sirve
    primero y lo que sobra se reparte por peso; si el piso ya se comió el cupo,
    nadie recibe extra y el total queda arriba de `cupo`, que es preferible a
    dejar departamentos en cero.
    """
    presentes = {d: u for d, u in candidatos.items() if u}
    if not presentes:
        return {}

    asignado = {d: min(piso, len(u)) for d, u in presentes.items()}
    resto = cupo - sum(asignado.values())
    if resto <= 0:
        return asignado

    # El reparto proporcional se hace sobre lo que queda **después** del piso:
    # si no, los departamentos grandes cobrarían dos veces por su tamaño.
    sobrantes = {d: len(u) - asignado[d] for d, u in presentes.items()}
    total = sum(sobrantes.values())
    if total <= 0:
        return asignado

    for depto, libres in sobrantes.items():
        asignado[depto] += min(libres, int(resto * libres / total))

    # El redondeo hacia abajo deja algunos lugares sin usar; se dan al que más
    # gente tenga sin cubrir, que es donde menos se nota el sesgo.
    faltan = cupo - sum(asignado.values())
    for depto, _ in sorted(sobrantes.items(), key=lambda x: -x[1]):
        if faltan <= 0:
            break
        libres = len(presentes[depto]) - asignado[depto]
        suma = min(libres, faltan)
        asignado[depto] += suma
        faltan -= suma

    return asignado


def sortear(candidatos: dict[str, list[Usuario]], cupo: int = CUPO,
            piso: int = PISO, semilla: int = SEMILLA) -> dict[str, list[Usuario]]:
    """La muestra de esta ventana, estratificada por departamento.

    Aleatoria y **reproducible**: con el mismo padrón y la misma semilla sale la
    misma muestra. Se ordena por handle antes de sortear porque el orden en que
    se descubrió la gente depende de en qué orden contestó X, y sin fijarlo el
    sorteo no se podría repetir.

    No se filtra por actividad a propósito. Como las consultas llevan 20 cuentas
    juntas, sumar a alguien que tuiteó tres veces en el año no cuesta casi nada,
    y es justamente la variedad que un corte por volumen se llevaría puesta.
    """
    cupos = _cupos(candidatos, cupo, piso)
    rng = random.Random(semilla)
    muestra: dict[str, list[Usuario]] = {}

    for depto in sorted(cupos):
        gente = sorted(candidatos[depto], key=lambda u: u.handle.casefold())
        n = min(cupos[depto], len(gente))
        muestra[depto] = sorted(rng.sample(gente, n),
                                key=lambda u: u.handle.casefold())
    return muestra


# ── Persistencia ─────────────────────────────────────────────────────────────
#
# El padrón se guarda para que no se rearme en cada corrida: descubrirlo cuesta
# miles de pedidos, y peor, si se rearmara cada noche la población se movería a
# mitad de la recolección de un mismo año y el corpus dejaría de ser una muestra
# de nada.

def ruta(anio: int, raiz: Path = RAIZ) -> Path:
    return raiz / f"{anio}.json"


def guardar(anio: int, muestra: dict[str, list[Usuario]],
            candidatos: dict[str, list[Usuario]] | None = None,
            raiz: Path = RAIZ) -> Path:
    """Deja el padrón en disco, con de dónde salió.

    Se guarda también cuánta gente había por departamento **antes** del sorteo:
    sin eso no se puede decir qué fracción de los uruguayos encontrados quedó
    representada, que es un número que la tesis va a necesitar.
    """
    destino = ruta(anio, raiz)
    destino.parent.mkdir(parents=True, exist_ok=True)
    datos = {
        "anio": anio,
        "cupo": CUPO,
        "piso": PISO,
        "semilla": SEMILLA,
        "encontrados": {d: len(u) for d, u in (candidatos or {}).items()},
        "muestra": {d: [u._asdict() for u in us] for d, us in muestra.items()},
    }
    destino.write_text(json.dumps(datos, ensure_ascii=False, indent=1),
                       encoding="utf-8")
    return destino


def cargar(anio: int, raiz: Path = RAIZ) -> dict[str, list[Usuario]] | None:
    """El padrón guardado, o `None` si todavía no se armó."""
    origen = ruta(anio, raiz)
    if not origen.exists():
        return None
    datos = json.loads(origen.read_text(encoding="utf-8"))
    return {d: [Usuario(**u) for u in us]
            for d, us in (datos.get("muestra") or {}).items()}


def resumen(muestra: dict[str, list[Usuario]],
            candidatos: dict[str, list[Usuario]] | None = None) -> dict:
    """Lo que conviene que quede en el log de la corrida."""
    sin_esp = len(muestra.get(SIN_ESPECIFICAR, []))
    total = sum(len(u) for u in muestra.values())
    salida = {
        "sorteados": total,
        "departamentos": len(muestra),
        "sin_especificar": sin_esp,
    }
    if candidatos:
        hallados = sum(len(u) for u in candidatos.values())
        salida["encontrados"] = hallados
        salida["fraccion"] = round(total / hallados, 3) if hallados else None
    return salida
