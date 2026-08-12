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
 
`docs`, `ci`, `feat`, `fix`, `refactor`, `ui`, `test`
 
### Scopes permitidos (opcionales)
 
`mariadb`, `db_manager`, `orchestrador`, `api`, `frontend`, `config`

### Ejemplos
 
✅ Válidos:
```
feat(api): agregar endpoint de búsqueda por keyword
fix(db_manager): corregir migración duplicada
docs: actualizar README de instalación
refactor(frontend): simplificar componente de login
```
 
❌ Inválidos:
```
Agregué el endpoint nuevo        # falta tipo
Feat: nuevo endpoint             # tipo con mayúscula
feat(backend): ...               # "backend" no es un scope válido
```
 
---

</details>

# uy-social-topic-modeling

Análisis de tópicos en redes sociales con participación uruguaya mediante técnicas de NLP.

## Arquitectura

```
backend/
├── lib/                 # Librerías compartidas: se importan, no son contenedores
│   ├── db_manager/       # Único acceso a la base (modelos, migraciones, CRUD)
│   └── nlp_processor/    # Tópicos y embeddings — pendiente
├── api/                 # FastAPI. Única puerta pública
└── orchestrator/        # Corre según `schedule` en la DB — esqueleto
frontend/                # Streamlit. Solo habla con api/
```

El frontend solo consume la API. `api` y `orchestrator` importan `lib/` en su
propio proceso, así el trabajo pesado (scrapear, calcular embeddings sobre el
corpus entero) no pasa por HTTP. **Nadie toca MariaDB salvo `db_manager`.**

La API y el orquestador **no se hablan entre sí**: se coordinan a través de la
tabla `schedule`. El frontend cambia un horario, la API lo escribe, y el
orquestador lo lee en su próximo ciclo.

Hoy levantan los cuatro contenedores. El orquestador todavía es un esqueleto
—se conecta a la base y espera, sin disparar tareas— y `nlp_processor` está
pendiente.

## Las dos bases

Ambas tienen el mismo esquema:

| Base | Para qué |
|---|---|
| `social_media_db` | **Viva.** El orquestador la sigue llenando todos los días. |
| `social_media_db_frozen` | **Congelada.** Una foto del corpus, para que los experimentos den resultados comparables entre sí. |

Los datos scrapeados quedan quietos en la congelada, pero los derivados
(`run`, `dynamic_topics`, `message_versions`) siguen creciendo ahí: es donde se
trabaja.

---

# Levantar el proyecto desde cero

Requisitos: **Docker**. Python 3.11+ solo si querés usar las herramientas de
`db_manager` (`menu.py`, `backup.py`) desde tu máquina.

## 1. Variables de entorno

```bash
cp .env.example .env
```

Completá **`DB_PASSWORD`** con la contraseña que quieras. Es la que usa MariaDB
al inicializarse, así que **no tiene que coincidir con la de nadie más**: cada
uno tiene su base local.

Las `YT_API_KEY` se pueden dejar vacías — solo hacen falta para el scraper.

## 2. Levantar todo

```bash
docker compose up -d --build
```

Esto levanta MariaDB (con las dos bases, vacías), la API, el orquestador y el
frontend. Confirmá que arrancaron con `docker ps`; la base pasa a `healthy` en
unos segundos.

- Frontend: <http://localhost:8808>
- API: <http://localhost:8404/health>

> Hasta que no corras el paso 3, la base está vacía y el dashboard va a mostrar
> un error: todavía no existen las tablas. Es esperable.

> **¿Ya tenías el volumen de antes?** Las dos bases se crean solo cuando el
> volumen está vacío, así que si venís de una instalación previa te va a faltar
> la congelada. Creala a mano una vez:
>
> ```bash
> docker exec -i mi_mariadb mariadb -uroot -p<password> < docker/mariadb-init/01-crear-bases.sql
> ```

## 3. Crear el esquema

Alembic viene dentro de la imagen de `api`, así que no hace falta instalar nada:

```bash
docker exec api sh -c 'cd /app/lib/db_manager && alembic upgrade head'
docker exec -e DB_NAME=social_media_db_frozen api sh -c 'cd /app/lib/db_manager && alembic upgrade head'
```

Es la misma cadena de migraciones corrida dos veces, una por base. Cada una
lleva su propio control de versión, así que no hace falta nada especial.

<details>
<summary>Alternativa: correrlo desde tu máquina</summary>

```bash
cd backend/lib/db_manager
python -m venv .venv
.venv/Scripts/activate            # Linux/macOS: source .venv/bin/activate
pip install -r requirements.txt

alembic upgrade head                                  # base viva
DB_NAME=social_media_db_frozen alembic upgrade head   # base congelada
```
</details>

## 4. Cargar los datos

Pedile el dump al equipo (`solo_datos_*.sql.gz`), dejalo en
`backend/lib/db_manager/backups/` y desde `backend/`:

```bash
python -m lib.db_manager.backup
```

Elegí **`📂 Cargar / restaurar backup`**, seleccioná el archivo y confirmá.

> Este paso va **después** del `alembic upgrade head`. El dump trae solo
> `INSERT`s, no crea tablas: contra una base vacía falla.

## 5. Verificar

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
| `python -m lib.db_manager.backup` | Backups: generar, restaurar, listar, borrar y **congelar el corpus**. |

Y desde `backend/lib/db_manager/`:

| Comando | Para qué |
|---|---|
| `alembic upgrade head` | Aplicar las migraciones pendientes. |
| `alembic current` | Ver en qué revisión está la base. |

## Congelar el corpus

Cuando quieras fijar una foto para empezar a experimentar, desde `backend/`:

```bash
python -m lib.db_manager.backup     # opción "❄️ Congelar corpus"
```

Copia la viva sobre la congelada. Pide confirmación escribiendo el nombre de la
base, porque **pisa todo lo que haya** en la congelada, incluidos resultados de
experimentos anteriores.

## Cuando cambia el esquema

Si alguien commitea una migración, después del `git pull` **aplicala vos** — en
las dos bases:

```bash
docker compose up -d --build api                      # la imagen trae la migración nueva
docker exec api sh -c 'cd /app/lib/db_manager && alembic upgrade head'
docker exec -e DB_NAME=social_media_db_frozen api sh -c 'cd /app/lib/db_manager && alembic upgrade head'
```

Git te trae el archivo, pero no toca tu base. Si te lo salteás, vas a ver
errores de "columna no existe".

Cómo crear migraciones nuevas está en
[`backend/lib/db_manager/README.md`](backend/lib/db_manager/README.md).
