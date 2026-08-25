"""
Componente compartido: llamadas a la API. El frontend nunca toca la base.

Devuelven `(datos, error)` en vez de lanzar: en una página de Streamlit un error
de red se muestra en pantalla, no corta el render.
"""

import os

import requests

API_BASE = os.getenv("API_BASE_URL", "http://api:8404")

# Corto a propósito: varias vistas refrescan solas y una request colgada dejaría
# el panel congelado sin explicación.
TIMEOUT = 10

# Crear un snapshot cuenta el corpus entero: con 12,5M de mensajes tarda unos 15
# segundos, muy por encima del default.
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
        try:
            detalle = e.response.json().get("detail", e.response.text)
        except Exception:
            detalle = e.response.text
        return None, f"Error {e.response.status_code}: {detalle}"


def fetch_silencioso(endpoint: str):
    """Como `fetch`, pero un 404 devuelve `(None, None)`.

    Una tarea recién encolada no tiene log hasta que el orquestador la levanta:
    eso es un estado normal, no un error para pintar en rojo.
    """
    datos, error = fetch(endpoint)
    if error and error.startswith("Error 404"):
        return None, None
    return datos, error
