"""
Componente compartido: llamadas a la API. El frontend nunca toca la base.

Devuelven `(datos, error)` en vez de lanzar: en una página de Streamlit un error
de red se muestra en pantalla, no corta el render.
"""

import os

import requests

API_BASE = os.getenv("API_BASE_URL", "http://api:8404")

# La API vista desde el navegador, no desde este contenedor: para los links de
# descarga, que los resuelve el navegador de quien mira la página. El puerto es
# el que publica docker-compose.yml, y el navegador corre en la misma máquina.
# 127.0.0.1 y no localhost: en Windows, localhost puede ir primero por IPv6.
API_PUBLICA = "http://127.0.0.1:8404"

# Corto a propósito: varias vistas refrescan solas y una request colgada dejaría
# el panel congelado sin explicación.
TIMEOUT = 10

# Crear un snapshot cuenta el corpus entero: con 12,5M de mensajes tarda unos 15
# segundos, muy por encima del default.
TIMEOUT_LARGO = 180


def _detalle_legible(respuesta) -> str:
    """El `detail` de un error de la API, como texto para mostrar en pantalla.

    Un 422 no trae un string sino la lista de errores por campo que arma
    Pydantic, y volcarla cruda muestra el dict entero —`type`, `loc`, `url`— en
    el medio de un formulario. Se arma el texto con los `msg`, que es lo único
    que le sirve a quien está mirando.
    """
    try:
        cuerpo = respuesta.json()
    except ValueError:
        return respuesta.text

    detalle = cuerpo.get("detail", cuerpo) if isinstance(cuerpo, dict) else cuerpo
    if not isinstance(detalle, list):
        return str(detalle)

    motivos = []
    for error in detalle:
        if not isinstance(error, dict):
            motivos.append(str(error))
            continue
        # Pydantic le antepone "Value error, " a lo que levanta el validador.
        motivos.append(str(error.get("msg", error)).removeprefix("Value error, "))
    return " · ".join(motivos)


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
        elif method == "PUT":
            r = requests.put(url, json=payload, timeout=timeout)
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
        return None, f"Error {e.response.status_code}: {_detalle_legible(e.response)}"


def fetch_silencioso(endpoint: str):
    """Como `fetch`, pero un 404 devuelve `(None, None)`.

    Una tarea recién encolada no tiene log hasta que el orquestador la levanta:
    eso es un estado normal, no un error para pintar en rojo.
    """
    datos, error = fetch(endpoint)
    if error and error.startswith("Error 404"):
        return None, None
    return datos, error


def fetch_binario(endpoint: str, timeout: int = TIMEOUT_LARGO):
    """Como `fetch`, pero para endpoints que devuelven un archivo
    (`text/csv`, `application/x-yaml`) en vez de JSON — ver
    `Mensajes.descargar_csv_completo`, con el mismo patrón acá para que
    `Tareas.py` lo pueda reusar. Devuelve `(bytes, error)`.
    """
    url = f"{API_BASE}{endpoint}"
    try:
        r = requests.get(url, timeout=timeout, stream=True)
        r.raise_for_status()
        return r.content, None
    except requests.exceptions.ConnectionError:
        return None, f"No se puede conectar a la API en `{API_BASE}`."
    except requests.exceptions.Timeout:
        return None, f"La API tardó más de {timeout}s en responder (timeout)."
    except requests.exceptions.HTTPError as e:
        try:
            detalle = e.response.json().get("detail", e.response.text)
        except Exception:
            detalle = e.response.text
        return None, f"Error {e.response.status_code}: {detalle}"
    except requests.exceptions.RequestException as e:
        return None, f"Error de red al consultar la API: {e}"


def subir_archivo(endpoint: str, nombre_campo: str, nombre_archivo: str,
                   contenido: bytes, timeout: int = TIMEOUT_LARGO):
    """Como `fetch(..., method='POST')`, pero para un endpoint que espera un
    archivo (`multipart/form-data`, `UploadFile` del lado de FastAPI) en vez
    de un payload JSON — ver `POST /runs/{id_r}/importar`.
    """
    url = f"{API_BASE}{endpoint}"
    try:
        r = requests.post(
            url,
            files={nombre_campo: (nombre_archivo, contenido)},
            timeout=timeout,
        )
        r.raise_for_status()
        return r.json(), None
    except requests.exceptions.ConnectionError:
        return None, f"No se puede conectar a la API en `{API_BASE}`."
    except requests.exceptions.Timeout:
        return None, f"La API tardó más de {timeout}s en responder (timeout)."
    except requests.exceptions.HTTPError as e:
        try:
            detalle = e.response.json().get("detail", e.response.text)
        except Exception:
            detalle = e.response.text
        return None, f"Error {e.response.status_code}: {detalle}"
    except requests.exceptions.RequestException as e:
        return None, f"Error de red al consultar la API: {e}"
