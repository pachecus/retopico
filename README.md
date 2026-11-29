# uy-social-topic-modeling

Análisis de tópicos en redes sociales con participación uruguaya mediante técnicas de NLP.

## Mapa de la documentación

Cada carpeta importante tiene su README. Este es el punto de entrada a todos:

- **[`backend/`](backend/README.md)** — la API, las librerías y los orquestadores.
  - [`api/`](backend/api/README.md) — la API pública, en FastAPI.
  - **[`lib/`](backend/lib/README.md)** — las librerías compartidas.
    - [`db_manager/`](backend/lib/db_manager/README.md) — el único acceso a la base: esquema, migraciones y herramientas.
      - [`corpus_io.md`](backend/lib/db_manager/corpus_io.md) — cómo pasar el corpus a otra base.
    - **[`collectors/`](backend/lib/collectors/README.md)** — la base común de los recolectores y su contrato.
      - [`youtube/`](backend/lib/collectors/youtube/README.md) ·
        [`reddit/`](backend/lib/collectors/reddit/README.md) ·
        [`montevideoportal/`](backend/lib/collectors/montevideoportal/README.md) ·
        [`gameover/`](backend/lib/collectors/gameover/README.md) ·
        [`uruguaymilitaria/`](backend/lib/collectors/uruguaymilitaria/README.md) ·
        [`forobolso/`](backend/lib/collectors/forobolso/README.md)
    - [`preprocessing/`](backend/lib/preprocessing/README.md) — los pasos de limpieza de texto y los pipelines.
    - [`nlp_processor/`](backend/lib/nlp_processor/README.md) — los modelos de tópicos y los embeddings.
      - [`models/`](backend/lib/nlp_processor/models/README.md) — el contrato de un modelo y sus decisiones de diseño.
    - [`prompts_llm/`](backend/lib/prompts_llm/README.md) — los prompts del modelo LLM, que se crean y eligen desde el front.
    - [`evaluation/`](backend/lib/evaluation/README.md) — las métricas de calidad de un run.
    - [`joblog/`](backend/lib/joblog/README.md) — el log de las corridas.
    - [`dominio/`](backend/lib/dominio/README.md) — los estados de una tarea y las reglas que comparten todos los procesos.
    - [`resultado_modelo/`](backend/lib/resultado_modelo/README.md) — el formato del resultado de un modelo del cluster.
  - **[`orchestrators/`](backend/orchestrators/README.md)** — los procesos que ejecutan.
    - [`collection/`](backend/orchestrators/collection/README.md) — el scheduler de los recolectores.
    - [`processing/`](backend/orchestrators/processing/README.md) — la cola de preprocesamiento, modelos y evaluaciones.
    - [`cluster/`](backend/orchestrators/cluster/README.md) — cómo lanzar una tarea en ClusterUY.
      - [`cluster_preprocessing/`](backend/orchestrators/cluster/cluster_preprocessing/README.md) — el ejecutor de preprocesamiento del cluster.
      - [`cluster_modeling/`](backend/orchestrators/cluster/cluster_modeling/README.md) — el ejecutor de modelos del cluster.
  - [`tests/`](backend/tests/README.md) — los tests con pytest, contra una base de prueba aparte.
- **[`frontend/`](frontend/README.md)** — ReTópico, la interfaz, en Streamlit.

En este mismo archivo: [arquitectura](#arquitectura),
[recorrido de los datos](#el-recorrido-de-los-datos),
[puesta en marcha](#levantar-el-proyecto-desde-cero) y
[convenciones de ramas y commits](#convenciones).

## Arquitectura

```
backend/
├── lib/                  # Librerías compartidas: se importan, no son contenedores
│   ├── db_manager/        # Único acceso a la base (modelos, migraciones, CRUD)
│   ├── preprocessing/     # Limpieza de texto: pasos que se encadenan en un pipeline
│   ├── nlp_processor/     # Modelos de tópicos (BTM, BDP, BERTopic, LDA, GSDMM, ETM, LLM) y embeddings
│   ├── prompts_llm/       # Prompts del modelo LLM: un YAML por prompt, fuera de git
│   ├── evaluation/        # Métricas de calidad sobre los tópicos de un run
│   ├── resultado_modelo/  # Formato del resultado de un modelo corrido en el cluster
│   ├── dominio/           # Estados de una tarea y reglas que comparten todos los procesos
│   ├── collectors/        # Un módulo por red social
│   └── joblog/            # Log de corridas en JSONL, compartido
├── api/                  # FastAPI. Única puerta pública
└── orchestrators/
    ├── collection/            # Dispara por reloj, lee `schedule`
    ├── processing/            # Consume la cola de `run`
    └── cluster/               # Jobs de SLURM: lanza los dos de abajo para una tarea
        ├── cluster_preprocessing/ # Preprocesamiento en el cluster: CSV y YAML, sin base
        └── cluster_modeling/      # Modelos en el cluster: CSV y YAML, sin base
frontend/                 # Streamlit. Solo habla con api/
```

El frontend solo consume la API. Los tres servicios de backend importan `lib/`
en su propio proceso, así el trabajo pesado (recolectar, calcular embeddings sobre
el corpus entero) no pasa por HTTP. **Nadie toca MariaDB salvo `db_manager`.**

```mermaid
flowchart TB
    NAV["Navegador"]

    subgraph DOCKER ["Docker Compose"]
        FE["frontend<br/>Streamlit · puerto 8808"]

        subgraph BACK ["Procesos del backend · cada uno importa lib/"]
            direction LR
            API["api<br/>FastAPI · puerto 8404"]
            SO["collection_orchestrator<br/>dispara por reloj"]
            PO["processing_orchestrator<br/>consume la cola de tareas"]
        end

        DB[("db · MariaDB")]
        LOGS[/"volumen logs<br/>un .jsonl por corrida"/]
    end

    FUENTES["Redes sociales y foros"]
    CLUSTER["ClusterUY<br/>ejecutores sin base"]

    NAV --> FE
    FE -->|HTTP| API
    BACK ==>|leen y escriben| DB
    BACK -.->|logs| LOGS
    SO -->|recolecta| FUENTES
    API -.->|archivos| CLUSTER
```

Los tres procesos del backend leen y escriben en la base, siempre por
`lib/db_manager`. Las flechas punteadas son archivos: los orquestadores escriben
el log de cada corrida en el volumen `logs` y la API los lee para servirlos al
frontend. El cluster no está conectado al resto: lo que va y viene son archivos
que la API exporta e importa.

### Los dos orquestadores

Son dos animales distintos y por eso viven en contenedores separados:

| | Dispara por | Lee | Duración típica |
|---|---|---|---|
| `collection` | reloj | `schedule` | minutos |
| `processing` | demanda | `run` | horas |

Uno es un *scheduler* y el otro un *consumidor de cola*. Además, una corrida de
modelo no tiene por qué arrastrar al recolector si se cae, y sus dependencias
(bertopic, sentence-transformers) son mucho más pesadas.

**Ninguno se habla con la API.** Se coordinan por la base: el frontend cambia un
horario o encola una corrida, la API lo escribe, y el orquestador lo lee en su
próximo ciclo. Ninguno de los dos necesita que el otro esté vivo.

El cableado está entero en los dos: selección, lock, cierre, reset, parada y
logs. De los ejecutores, `collection` despacha a `lib/collectors` por la red social
del job y tiene portados los seis: **YouTube**, **GameOver Uruguay**,
**Reddit**, **UruguayMilitaria**, **Montevideo Portal** y **ForoBolso**.
`processing` preprocesa y corre los modelos de `lib/nlp_processor/` (BTM,
BDP, BERTopic, LDA, GSDMM, ETM y LLM).

Lo pesado se puede correr en el cluster: al encolar, "Ejecutar en el cluster" deja
la corrida fuera del orquestador local; se exporta, se lanza con un solo comando
(que encadena preprocesamiento y modelo si hacen falta los dos) y se importa el
resultado desde el frontend. Ver el
[README de cluster](backend/orchestrators/cluster/README.md).

### Estados de un job

Los mismos cinco para `schedule`, `run` y `evaluation`:

```
READY ──> RUNNING ──┬──> FINISHED     terminó bien
                    ├──> INTERRUPTED  timeout, o el proceso murió
                    └──> ERROR        error no controlado
```

`RUNNING` además de informar funciona como **lock**: sin él, una recolección de seis
horas se volvería a disparar en cada ciclo.

En `schedule`, `FINISHED` e `INTERRUPTED` vuelven a `READY` en el reset diario de
las 00:30. **`ERROR` queda afuera del reset**: es lo que persiste una parada hasta
que alguien la levante desde el frontend. Un `run` no vuelve a `READY` nunca — es
de un solo uso.

Cada job tiene además una **franja**: desde su ventana hasta esa hora más
`MAX_EXECUTION_TIME`. Pasada la franja no arranca, así que reactivar después de
una parada no relanza el día entero.

Si al arrancar el orquestador de recolección encuentra algo en `RUNNING`, el
contenedor murió a mitad de una corrida: **se detiene todo**, se escribe un
reporte de salud y queda esperando a que alguien reactive. Ver el
[README de recolección](backend/orchestrators/collection/README.md).

## El recorrido de los datos

Un mensaje pasa por cuatro etapas, y cada una deja su resultado en la base para
que la siguiente lo lea:

```mermaid
flowchart LR
    F["Redes sociales<br/>y foros"]
    M[("forum · thread<br/>messages")]
    S["snapshot<br/>corte reproducible"]
    V[("message_versions<br/>textos limpios")]
    T[("dynamic_topics<br/>message_dt · thread_dt")]
    E[("evaluation<br/>métricas del run")]
    P["Página de Tópicos"]

    F -->|recolección| M
    M -->|se fija| S
    S -->|preprocesamiento<br/>un pipeline de pasos| V
    V -->|modelo de tópicos<br/>BTM, BDP, BERTopic, LDA, GSDMM, ETM o LLM| T
    T -->|evaluación| E
    T --> P
    E --> P
```

| Etapa | Quién la hace | Qué deja |
|---|---|---|
| Recolección | `orchestrators/collection` con `lib/collectors` | Los mensajes crudos, en `messages`. |
| Preprocesamiento | `orchestrators/processing` con `lib/preprocessing` | Una versión limpia de cada mensaje por pipeline, en `message_versions`. |
| Modelo de tópicos | `orchestrators/processing` con `lib/nlp_processor` | Los tópicos del run y a cuál se asignó cada mensaje e hilo. |
| Evaluación | `orchestrators/processing` con `lib/evaluation` | Las métricas de calidad del run, en `evaluation`. |

El snapshot no es una etapa sino el corte sobre el que corren las otras: fija
qué mensajes había cargados, para que dos runs sean comparables. Preprocesamiento
y modelo se pueden correr también en el cluster, con los mismos resultados.

## Corpus reproducible: los snapshots

Para que dos corridas del modelo sean comparables hace falta que corran sobre el
mismo corpus, aunque el recolector siga trayendo mensajes. Eso se resuelve con la
tabla `snapshot`: guarda el `id_m` más alto del momento, y las corridas filtran
por él.

Antes esto era una segunda base con una copia entera del corpus. Ya no: eran
12,5 millones de filas duplicadas en disco y la cadena de migraciones había que
correrla dos veces.

Un detalle que conviene tener claro: el corte es por **orden de inserción**, no
por fecha del mensaje. Una recolección puede traer mensajes viejos y entran igual con
`id_m` alto. El rango de fechas, cuando hace falta, va aparte en los parámetros
de la corrida. Los dos filtros son complementarios: el snapshot dice *qué había
cargado*, los parámetros dicen *qué ventana temporal usar*.

## Zona horaria

Todos los contenedores corren en `America/Montevideo` y MariaDB con
`--default-time-zone=-03:00`. No es cosmético: el orquestador de recolección
dispara comparando `CURTIME()` contra la hora del job, y con el default UTC un
schedule de las 03:00 saldría a medianoche hora local.

Va el offset fijo y no el nombre de la zona porque los nombres necesitan las
tablas de timezone importadas dentro de la base, que la imagen no trae. Uruguay
no tiene horario de verano desde 2015, así que `-03:00` es exacto.

---

# Levantar el proyecto desde cero

Requisitos: **Docker**, y Python 3.11+ para las herramientas de `db_manager`
(`menu.py`, `backup.py`), que corren en tu máquina y se usan para cargar los
datos.

## 1. Variables de entorno

```bash
cp .env.example .env
```

Completá **`DB_PASSWORD`** con la contraseña que quieras. Es la que usa MariaDB
al inicializarse, así que **no tiene que coincidir con la de nadie más**: cada
uno tiene su base local.

`YT_API_KEY_1`, la key de YouTube, se puede dejar vacía si no vas a recolectar
YouTube: el resto del sistema levanta igual, y sólo ese job cierra en `ERROR`
si falta.

El resto de las variables son opcionales y están explicadas en el propio
`.env.example`. La que conviene completar es **`USUARIO`**, con tu nombre: sin
ella los runs que encoles quedan sin autor y su ficha no se puede exportar.

## 2. Levantar todo

```bash
docker compose up -d --build
```

Esto levanta los cinco contenedores: MariaDB, la API, los dos orquestadores y el
frontend. Confirmá que arrancaron con `docker ps`; la base pasa a `healthy` en
unos segundos.

- Frontend: <http://localhost:8808>
- API: <http://localhost:8404/health>

> Hasta que no corras el paso 3, la base está vacía y el dashboard va a mostrar
> un error: todavía no existen las tablas. Es esperable.

> **¿Venís de antes de esta versión?** Tenés una base `social_media_db_frozen`
> dando vueltas que ya no usa nadie. Borrala cuando quieras:
>
> ```bash
> docker exec mi_mariadb mariadb -uroot -p<password> -e "DROP DATABASE social_media_db_frozen"
> ```
>
> Los snapshots la reemplazan. Y si tu `.env` todavía tiene `DB_NAME_FROZEN`,
> podés sacarlo: ya no lo lee nadie.

## 3. Crear el esquema

Alembic viene dentro de la imagen de `api`, así que no hace falta instalar nada:

```bash
docker exec api sh -c 'cd /app/lib/db_manager && alembic upgrade head'
```

<details>
<summary>Alternativa: correrlo desde tu máquina</summary>

Con el entorno del paso 4 activado:

```bash
cd backend/lib/db_manager
alembic upgrade head
```
</details>

## 4. Entorno local para las herramientas

Cargar los datos y explorar la base se hace con las herramientas de
`db_manager`, que corren en tu máquina y necesitan su propio entorno:

```bash
cd backend/lib/db_manager
python -m venv .venv
.venv/Scripts/activate            # Linux/macOS: source .venv/bin/activate
pip install -r requirements.txt
```

## 5. Cargar los datos

Pedile el dump al equipo (`solo_datos_*.sql.gz`), dejalo en
`backend/lib/db_manager/backups/` y, con el entorno activado, desde `backend/`:

```bash
python -m lib.db_manager.backup
```

Elegí **`📂 Cargar / restaurar backup`**, seleccioná el archivo y confirmá.

> Este paso va **después** del `alembic upgrade head`. El dump trae solo
> `INSERT`s, no crea tablas: contra una base vacía falla.

## 6. Verificar

Abrí <http://localhost:8808> — deberías ver los totales del corpus. O desde la
consola, en `backend/`:

```bash
python -m lib.db_manager.menu
```

---

## Herramientas

Se corren desde `backend/`, con el venv activado:

| Comando | Para qué |
|---|---|
| `python -m lib.db_manager.menu` | Explorar la base: foros, threads, mensajes, consola SQL. |
| `python -m lib.db_manager.backup` | Backups: generar, restaurar, listar y borrar. |

Y desde `backend/lib/db_manager/`:

| Comando | Para qué |
|---|---|
| `alembic upgrade head` | Aplicar las migraciones pendientes. |
| `alembic current` | Ver en qué revisión está la base. |

## Fijar un snapshot

Cuando quieras empezar a experimentar sobre un corpus que no se mueva, andá a
**💾 Snapshots** en el frontend, ponele un nombre y listo. Tarda unos quince
segundos: cuenta el corpus una única vez para no tener que barrerlo después en
cada consulta.

Ese snapshot después se elige al encolar una tarea, en **⚙️ Tareas**.

## Ver qué está pasando

Cada corrida deja un archivo `.jsonl` en un volumen compartido, y la API los
sirve al frontend:

- **🌐 Recolección** — estado de cada job y el log de cada una de sus corridas.
- **⚙️ Tareas** — la cola de procesamiento, con el estado y el log refrescándose solos.

Las dos páginas espejan los dos orquestadores: **Recolección** ↔
`orchestrators/collection`, **Tareas** ↔ `orchestrators/processing`.

Desde la consola, `docker logs collection_orchestrator` muestra lo mismo: los
orquestadores escriben cada línea al archivo y a stdout.

## Rebuildear con el sistema andando

Primero: **casi nunca hace falta**. El código va montado como volumen
(`./backend/lib:/app/lib` y equivalentes), así que un `git pull` o una edición ya
están adentro del contenedor. `--build` sólo se necesita cuando cambia un
`requirements.txt` o un `Dockerfile`. Para tomar código nuevo alcanza con
reiniciar el servicio.

Cuando sí haga falta, **fijate antes que no haya una corrida en curso**:

```bash
echo "SELECT service_s, status_s FROM schedule WHERE status_s = 'RUNNING';" | docker compose exec -T db sh -lc 'mariadb -uroot -p"$MARIADB_ROOT_PASSWORD" social_media_db'
```

En una sola línea y con el SQL por stdin a propósito: así corre igual en bash y
en PowerShell. Con `-e "..."` PowerShell se come las comillas anidadas y a
`mariadb` le llega la consulta cortada.

Sin filas, adelante:

```bash
docker compose up -d --build
```

Con filas, **esperá**. Rebuildear mata el proceso a mitad de la corrida y el
schedule queda en `RUNNING`. Al arrancar de nuevo eso se lee como corrida
colgada y dispara la parada total: todos los jobs pasan a `ERROR` y el
orquestador queda bloqueado hasta que una persona lo reactive desde el frontend.
El detalle está en [`orchestrators/collection/README.md`](backend/orchestrators/collection/README.md),
sección «La parada».

La regla es el estado, no el reloj: la consulta vale aunque cambien las franjas.
Como atajo, las corridas caen en las franjas de los schedules configurados, que
se ven en la página **🌐 Recolección**.

## Cuando cambia el esquema

Si alguien commitea una migración, después del `git pull` **aplicala vos**:

```bash
docker exec api sh -c 'cd /app/lib/db_manager && alembic upgrade head'
```

No hace falta rebuildear: `lib/` va montado, así que la migración ya está
adentro del contenedor. Git te trae el archivo, pero no toca tu base. Si te lo salteás, vas a ver
errores de "columna no existe".

Cómo crear migraciones nuevas está en
[`backend/lib/db_manager/README.md`](backend/lib/db_manager/README.md).

---

# Convenciones

<details>

<summary>🌿 Nombres de Branch</summary>

### Formato

```
tipo/descripcion
```

### Ramas troncales (excepción)

Las siguientes ramas están exentas de este formato:

- `main`
- `master`
- `develop`
- `experimentation`

### Tipos permitidos

| Tipo | Uso |
|------|-----|
| `feature` | Nueva funcionalidad |
| `bugfix` | Corrección de un bug |
| `hotfix` | Corrección urgente sobre producción |
| `release` | Preparación de una release |
| `chore` | Tareas de mantenimiento (configs, deps, etc.) |
| `exp` | Experimentos |

### Descripción

- Solo minúsculas y números (`a-z`, `0-9`).
- Palabras separadas por guiones medios (`-`).
- Sub-partes de una palabra (versiones, extensiones lógicas) separadas por punto (`.`).

### Ejemplos

✅ Válidos:
```
feature/login-form
bugfix/fix-null-pointer
hotfix/fix-crash.v2
chore/update-deps
exp/nlp-model.v3
```

❌ Inválidos:
```
Feature/Login-Form        # mayúsculas no permitidas
feature_login             # falta el "/", usa "_" en vez de "-"
login-form                # falta el tipo
feature/login_form        # "_" no permitido en la descripción
```

---

</details>

<details>

<summary>📝 Mensajes de Commit</summary>

### Formato

```
tipo(scope opcional): descripción
```

### Tipos permitidos

`docs`, `ci`, `feat`, `fix`, `refactor`, `ui`, `test`, `chore`

### Scopes permitidos (opcionales)

`frontend`, `api`, `db_manager`, `mariadb`, `orchestrator`, `cluster`, `nlp`, `collectors`, `preprocessing`, `evaluation`, `config`

### Largo

El encabezado (la primera línea del mensaje) no puede pasar de 100 caracteres.

### Ejemplos

✅ Válidos:
```
feat(api): agregar endpoint de búsqueda por keyword
fix(db_manager): corregir migración duplicada
docs: actualizar README de instalación
refactor(frontend): simplificar componente de login
feat(nlp): agregar estrategia de agrupación al modelo LLM
```

❌ Inválidos:
```
Agregué el endpoint nuevo        # falta tipo
Feat: nuevo endpoint             # tipo con mayúscula
feat(backend): ...               # "backend" no es un scope válido
```

---

</details>
