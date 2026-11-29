"""
Componente compartido: llamadas a la API. El frontend nunca toca la base.

Devuelven `(datos, error)` en vez de lanzar: en una página de Streamlit un error
de red se muestra en pantalla, no corta el render.

Es el único cliente del frontend. Hay dos formas, porque `Mensajes.py` y
`Pipelines.py` tenían su propio cliente y se conservó lo que hacía cada uno:

- `fetch`, el de casi todas las páginas: espera 10 s, muestra legible el
  detalle de un 422 y no atrapa un error de red que no sea de conexión, de
  tiempo de espera o HTTP, ni una respuesta que no es JSON: esos salen como
  excepción.
- `leer` (el de `Mensajes.py`) y `pedir` (el de `Pipelines.py`): esperan 15 s,
  muestran el `detail` tal cual viene y atrapan cualquier error de red. `pedir`
  además devuelve `{}` si una respuesta 2xx no trae JSON.

`fetch_binario` y `subir_archivo` son para archivos, de vuelta y de ida.
"""

import os

import requests

API_BASE = os.getenv("API_BASE_URL", "http://api:8404")

# La API vista desde el navegador, para los links de descarga: el puerto que publica
# docker-compose.yml. 127.0.0.1 porque en Windows localhost puede ir por IPv6.
API_PUBLICA = "http://127.0.0.1:8404"

# Corto a propósito: varias vistas refrescan solas y una request colgada dejaría
# el panel congelado sin explicación.
TIMEOUT = 10

# Crear un snapshot cuenta el corpus entero: con 12,5M de mensajes tarda unos 15
# segundos, muy por encima del default.
TIMEOUT_LARGO = 180

# Lo que esperaban los clientes propios de Mensajes y Pipelines (ver `leer` y `pedir`).
TIMEOUT_DE_PAGINA = 15


def _sin_conexion() -> str:
    return f"No se puede conectar a la API en `{API_BASE}`."


def _vencido(timeout) -> str:
    """El mensaje de todos menos `fetch`, que dice "no respondió en N segundos"."""
    return f"La API tardó más de {timeout}s en responder (timeout)."


def _detalle_crudo(respuesta) -> str:
    """El `detail` de un error tal cual viene: una lista de errores de Pydantic sale
    como lista. Es lo que muestran `leer`, `pedir` y `fetch_binario`; `fetch` y
    `subir_archivo` usan `_detalle_legible`."""
    try:
        return respuesta.json().get("detail", respuesta.text)
    except Exception:
        return respuesta.text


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
        return None, _sin_conexion()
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


def fetch_binario(endpoint: str, timeout: int = TIMEOUT_LARGO, params: dict | None = None):
    """Como `fetch`, pero para endpoints que devuelven un archivo
    (`text/csv`, `application/x-yaml`) en vez de JSON: la API lo manda en
    streaming y se lee el contenido crudo. Devuelve `(bytes, error)`, con los
    mensajes de `leer`.
    """
    url = f"{API_BASE}{endpoint}"
    try:
        r = requests.get(url, params=params, timeout=timeout, stream=True)
        r.raise_for_status()
        return r.content, None
    except requests.exceptions.ConnectionError:
        return None, _sin_conexion()
    except requests.exceptions.Timeout:
        return None, _vencido(timeout)
    except requests.exceptions.HTTPError as e:
        return None, f"Error {e.response.status_code}: {_detalle_crudo(e.response)}"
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
        return None, _sin_conexion()
    except requests.exceptions.Timeout:
        return None, _vencido(timeout)
    except requests.exceptions.HTTPError as e:
        return None, f"Error {e.response.status_code}: {_detalle_legible(e.response)}"
    except requests.exceptions.RequestException as e:
        return None, f"Error de red al consultar la API: {e}"


def leer(endpoint: str, params: dict | None = None, timeout: int = TIMEOUT_DE_PAGINA):
    """GET con parámetros, el de `Mensajes.py`. Devuelve `(datos, error)`.

    A diferencia de `fetch`, atrapa cualquier error de red (también una
    respuesta que no es JSON) y muestra el `detail` de un error tal cual viene.
    """
    try:
        r = requests.get(f"{API_BASE}{endpoint}", params=params, timeout=timeout)
        r.raise_for_status()
        return r.json(), None
    except requests.exceptions.ConnectionError:
        return None, _sin_conexion()
    except requests.exceptions.Timeout:
        return None, _vencido(timeout)
    except requests.exceptions.HTTPError as e:
        return None, f"Error {e.response.status_code}: {_detalle_crudo(e.response)}"
    except requests.exceptions.RequestException as e:
        return None, f"Error de red al consultar la API: {e}"


def pedir(method: str, endpoint: str, timeout: int = TIMEOUT_DE_PAGINA, **kwargs):
    """Cualquier método, el de `Pipelines.py`: `kwargs` va directo a
    `requests.request` (`params=`, `json=`). Devuelve `(datos, error)`; una
    respuesta 2xx sin JSON da `{}`. Los errores, como en `leer`.
    """
    try:
        r = requests.request(method, f"{API_BASE}{endpoint}", timeout=timeout, **kwargs)
        r.raise_for_status()
        try:
            return r.json(), None
        except ValueError:
            return {}, None
    except requests.exceptions.ConnectionError:
        return None, _sin_conexion()
    except requests.exceptions.Timeout:
        return None, _vencido(timeout)
    except requests.exceptions.HTTPError as e:
        return None, f"Error {e.response.status_code}: {_detalle_crudo(e.response)}"
    except requests.exceptions.RequestException as e:
        return None, f"Error de red al consultar la API: {e}"
