"""
Componente compartido: llamadas a la API.

El frontend nunca toca la base — todo pasa por acá. Cada función devuelve
`(datos, error)` en vez de lanzar: en una página de Streamlit, un error de red
es algo que se muestra en pantalla, no algo que corta el render.
"""

import os

import requests

API_BASE = os.getenv("API_BASE_URL", "http://api:8404")

# Corto a propósito: varias vistas refrescan solas cada pocos segundos, y una
# request colgada 30 segundos dejaría el panel congelado sin explicación.
TIMEOUT = 10

# Para lo que se sabe lento. Crear un snapshot cuenta el corpus entero: con 12,5
# millones de mensajes tarda unos 15 segundos, y con el timeout normal la
# operación se completaba en la base pero el frontend mostraba un error.
TIMEOUT_LARGO = 180


def fetch(endpoint: str, method: str = "GET", payload: dict | None = None,
          timeout: int = TIMEOUT):
    """Llama a la API y devuelve `(datos, error)`. Uno de los dos es None."""
    url = f"{API_BASE}{endpoint}"
    try:
        if method == "GET":
            r = requests.get(url, timeout=timeout)
        elif method == "POST":
            r = requests.post(url, json=payload, timeout=timeout)
        elif method == "PATCH":
            r = requests.patch(url, json=payload, timeout=timeout)
        elif method == "DELETE":
            r = requests.delete(url, timeout=timeout)
        else:
            return None, f"Método HTTP no soportado: {method}"
        r.raise_for_status()
        return r.json(), None
    except requests.exceptions.ConnectionError:
        return None, f"No se puede conectar a la API en `{API_BASE}`."
    except requests.exceptions.Timeout:
        return None, f"La API no respondió en {timeout} segundos."
    except requests.exceptions.HTTPError as e:
        # La API devuelve el motivo en `detail`; mostrarlo es mucho más útil que
        # un "Error 400" pelado.
        try:
            detalle = e.response.json().get("detail", e.response.text)
        except Exception:
            detalle = e.response.text
        return None, f"Error {e.response.status_code}: {detalle}"


def fetch_silencioso(endpoint: str):
    """Como `fetch`, pero devuelve `(datos, None)` con datos vacíos si el recurso
    no existe todavía.

    Para los logs: un run recién encolado no tiene archivo hasta que el
    orquestador lo levanta, y eso es un estado normal, no un error que haya que
    pintar en rojo.
    """
    datos, error = fetch(endpoint)
    if error and error.startswith("Error 404"):
        return None, None
    return datos, error
