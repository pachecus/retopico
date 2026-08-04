# uy-social-topic-modeling

Análisis de tópicos en redes sociales con participación uruguaya mediante técnicas de NLP.

## Arquitectura objetivo

```
backend/
├── db_manager/       # Único punto de acceso a MariaDB (modelos SQLAlchemy + Alembic + CRUD)
├── orchestrator/      # Corre bajo el schedule configurado en la DB
├── nlp_processor/     # Activo/pasivo según config en la DB
└── api/                # API pública (FastAPI), habla con frontend y nlp_processor
frontend/
└── (Streamlit, solo habla con api/)
```

`db_manager` es el único componente con acceso directo a la base — el resto lo importa
como librería Python en vez de conectarse a MariaDB por su cuenta.

De estas piezas, hoy solo **`db_manager` + MariaDB** están implementadas. El resto son
carpetas esqueleto (ver el `README.md` de cada una) que se van a ir completando en PRs
futuras, una por vez.

---

# Levantar el proyecto desde cero

Requisitos: **Docker** y **Python 3.11+**.

## 1. Configurar las variables de entorno

```bash
cp .env.example .env
```

Abrí el `.env` y completá **`DB_PASSWORD`** con la contraseña que quieras. Es la que
va a usar MariaDB al inicializarse, así que **no tiene que coincidir con la de nadie
más del equipo** — cada uno tiene su propia base local.

Las `YT_API_KEY` se pueden dejar vacías: solo hacen falta para el scraper de YouTube,
no para levantar la base.

## 2. Levantar MariaDB

```bash
docker compose up -d
```

Esto crea el contenedor con la base `social_media_db` **vacía**. Podés confirmar que
terminó de arrancar cuando el estado pase a `healthy`:

```bash
docker ps
```

## 3. Instalar las dependencias de `db_manager`

```bash
cd backend/db_manager
python -m venv .venv
.venv/Scripts/activate      # en Linux/macOS: source .venv/bin/activate
pip install -r requirements.txt
```

## 4. Crear el esquema

```bash
alembic upgrade head
```

Esto crea las 12 tablas. Para confirmar:

```bash
alembic current      # debe mostrar la última revisión
```

En este punto ya tenés la base con la estructura completa, pero **sin datos**.

## 5. Cargar los datos

Pedile a alguien del equipo el dump de datos (`solo_datos_*.sql.gz`) y dejalo en
`backend/db_manager/backups/`. Después:

```bash
python backup.py
```

Elegí la opción **`📂 Cargar / restaurar backup`**, seleccioná el archivo de la lista
y confirmá.

> **Importante:** este paso va *después* del `alembic upgrade head`, nunca antes. El
> dump trae solo `INSERT`s, no crea tablas — si la base está vacía, falla.

Para que `backup.py` sepa contra qué contenedor trabajar, el `.env` tiene que tener
`DOCKER_CONTAINER=mi_mariadb` (ya viene así en el `.env.example`).

## 6. Verificar que quedó todo bien

```bash
python menu.py
```

Con la opción **`📊 Resumen general`** deberías ver las redes sociales cargadas y los
totales de foros, threads y mensajes.

---

## Herramientas de `db_manager`

| Comando | Para qué |
|---|---|
| `python menu.py` | Explorar la base: foros, threads, mensajes, búsqueda de texto y consola SQL. |
| `python backup.py` | Generar, restaurar, listar y borrar backups. |
| `alembic upgrade head` | Aplicar las migraciones pendientes. |
| `alembic current` | Ver en qué revisión está tu base. |

Ambos scripts se corren **desde `backend/db_manager/`**, con el venv activado.

## Cuando cambia el esquema

Si alguien commitea una migración nueva, después de hacer `git pull` **tenés que
aplicarla vos en tu base**:

```bash
cd backend/db_manager
alembic upgrade head
```

Git te trae el archivo de migración, pero no toca tu base de datos. Si te salteás
este paso, vas a ver errores del tipo "columna no existe".

El detalle de cómo crear migraciones nuevas está en
[`backend/db_manager/README.md`](backend/db_manager/README.md).
