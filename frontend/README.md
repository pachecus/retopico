# frontend

Dashboard en Streamlit. Solo habla con `api/` por HTTP — nunca con la base.

| | |
|---|---|
| Puerto | 8808 |
| A dónde apunta | `API_BASE_URL` (por defecto `http://api:8404`, la red interna de Docker) |

## Páginas

| Página | Para qué |
|---|---|
| 🏠 Dashboard | Totales del corpus y salud del sistema. |
| 📅 Scheduler | Jobs del orquestador de scraping: crear, pausar, editar, reactivar y ver sus logs. |
| ⚙️ Corridas | Encolar corridas y seguir su estado y su log en vivo. |
| 📸 Snapshots | Fijar y listar los cortes reproducibles del corpus. |
| 💬 Mensajes · 🧠 Tópicos | Pendientes. |

## Componentes compartidos

| Archivo | Qué es |
|---|---|
| `components/api.py` | Las llamadas a la API. Devuelven `(datos, error)` en vez de lanzar: en una página de Streamlit un error de red se muestra en pantalla, no corta el render. |
| `components/ui.py` | Badges de estado, render de logs y formateo de nombres de corrida. |
| `components/sidebar.py` | Navegación. |

## Lo que se refresca solo

Nada del backend es sincrónico: encolar una corrida devuelve enseguida y el
orquestador la levanta después. Por eso las vistas usan `st.fragment(run_every=…)`,
que reejecuta **sólo ese pedazo** de la página en vez de recargarla entera.

| Panel | Cada |
|---|---|
| Cola de corridas | 5 s |
| Log en vivo | 3 s |
| Lista de jobs | 10 s |

Un detalle que cuesta una tarde si se pasa por alto: **los selectores van afuera
del fragment**. Si el `st.selectbox` que elige qué log mirar se reejecutara con
el panel, la selección se perdería cada tres segundos.

## Dos cosas que se rompieron una vez y conviene no repetir

**Los `format_func` de un selectbox necesitan default.** El widget recuerda su
valor entre reruns; si ese id ya no está en la lista (un snapshot borrado, una
red social que alguien ocupó mientras tanto), un `next(...)` sin default lanza
`StopIteration` y **se cae la página entera**. Va siempre con un diccionario y
`.get(i, …)`.

**El timeout es por llamada.** El default son 10 segundos, corto a propósito
porque varios paneles refrescan solos y una request colgada dejaría el panel
congelado. Pero crear un snapshot cuenta el corpus entero y tarda unos 15: usa
`TIMEOUT_LARGO`. Sin eso la operación se completaba en la base y la pantalla
mostraba un error.

## Nada de ids en pantalla

Un `id_pp: 1` no le dice nada a un usuario. Los combos se arman por nombre y las
tarjetas muestran el nombre del pipeline, del modelo y del snapshot; los nombres
de archivo de log (`schedule_1_20260824_030000`) se muestran como fecha y hora.
Los ids viajan en los payloads y no se ven.
