"""
IMPORTANTE: estos modelos describen la base TAL COMO YA EXISTE.
No se debe correr nada que haga DROP/CREATE de estas tablas: la idea
es que Alembic, a partir de este punto, detecte que la base ya
coincide con estos modelos (con `alembic stamp head`) y de ahí en
adelante gestione los cambios futuros como migraciones incrementales.

Alembic gestiona los cambios como migraciones incrementales a partir de estos
modelos. Al tocar algo acá hay que generar la migración correspondiente y
revisarla a mano: `autogenerate` no detecta renombres ni cambios de tipo, y los
traduce como borrar + crear (ver el README de db_manager).
"""

from sqlalchemy import (
    Column, Integer, BigInteger, String, Float, TIMESTAMP, Date, JSON,
    ForeignKey, ForeignKeyConstraint, Index, UniqueConstraint, TIME, text
)
from sqlalchemy.dialects import mysql
from sqlalchemy.orm import relationship, declarative_base
from sqlalchemy.dialects.mysql import BIGINT as MYSQL_BIGINT

# BIGINT con autoincrement explícito: en MariaDB/MySQL funciona igual con
# BigInteger normal, pero algunos dialectos (ej. SQLite, usado en tests)
# necesitan esta variante para autoincrementar BIGINT correctamente.
BigIntPK = MYSQL_BIGINT().with_variant(Integer, "sqlite")

# Estados compartidos por `schedule`, `run` y `evaluation`. El orden importa:
# MariaDB guarda el ENUM como índice, así que un ORDER BY usa este orden.
# ERROR es terminal; FINISHED e INTERRUPTED vuelven solos a READY.
ESTADOS_JOB = ("READY", "RUNNING", "FINISHED", "INTERRUPTED", "ERROR")

Base = declarative_base()

### CONFIGURACION
class Config(Base):
    """Parámetros globales en clave/valor. Qué hace cada clave lo dice su
    propio `desc_cfg`.

    Tabla aparte y no columnas de `schedule` o `social_media`: son valores
    únicos para todo el sistema, y ahí serían una copia por fila que hay que
    mantener sincronizada.
    """
    __tablename__ = "config"

    key_cfg = Column(String(50), primary_key=True)
    value_cfg = Column(String(200), nullable=False)
    desc_cfg = Column(String(500))


### ORQUESTRATOR
class Schedule(Base):
    __tablename__ = "schedule"
    __table_args__ = (
        # MariaDB exige un indice sobre la columna de una FK. Hasta que id_sm
        # dejo de ser unica lo cubria el UNIQUE; ahora hay que declararlo.
        Index("ix_schedule_id_sm", "id_sm"),
    )

    id_schedule = Column(Integer, primary_key=True, autoincrement=True)
    # Sin UNIQUE: una red social puede tener varios schedules, sea a distintas
    # horas o con distintos `service_s`. Sigue siendo NOT NULL, así que todo
    # schedule apunta a una red.
    id_sm = Column(Integer, ForeignKey("social_media.id_sm"), nullable=False)
    service_s = Column(String(100), nullable=False)
    enabled_s = Column(mysql.BOOLEAN(), default=True)
    window_start_time_s = Column(TIME, nullable=False)
    # Se escribe al terminar, no al arrancar: es contra esta marca que el reset
    # diario decide qué vuelve a READY.
    last_run_s = Column(TIMESTAMP, nullable=True)
    # NOT NULL: el orquestador selecciona por `status_s = 'READY'`, y una fila en
    # NULL quedaría afuera de esa comparación para siempre.
    status_s = Column(mysql.ENUM(*ESTADOS_JOB), nullable=False, server_default="READY")

    red_social_1 = relationship("SocialMedia", back_populates="schedule_n")

### SOCIAL MEDIA BRANCH
class SocialMedia(Base):
    """Una red de la que se recolecta. `enabled_sm` en False es una red
    **retirada**: se dejó de recolectar, pero lo que aportó sigue siendo corpus.

    Es una columna y no `external_id_f = NULL` en cada foro de la red: eso los
    saca de la cuenta de cobertura igual, pero se lee como "mal configurado" y el
    frontend ofrece un campo para corregirlo. Retirar es una decisión, no un
    error.
    """
    __tablename__ = "social_media"

    id_sm = Column(Integer, primary_key=True, autoincrement=True)
    name_sm = Column(String(50), nullable=False)
    # NOT NULL con default: en NULL quedaría afuera del filtro de cobertura y de
    # selección de tareas sin que nada lo avise. Mismo motivo que `status_s`.
    enabled_sm = Column(mysql.BOOLEAN(), nullable=False, server_default=text("1"))

    forum_n = relationship("Forum", back_populates="red_social_1")
    schedule_n = relationship("Schedule", back_populates="red_social_1")

class Forum(Base):
    """Lo que agrupa hilos en una red: un canal de YouTube, un subreddit, un
    foro de discusión."""
    __tablename__ = "forum"
    __table_args__ = (
        UniqueConstraint("id_sm", "external_id_f", name="ux_forum_externo"),
    )

    id_f = Column(Integer, primary_key=True, autoincrement=True)
    id_sm = Column(Integer, ForeignKey("social_media.id_sm"), nullable=False)
    name_f = Column(String(200), nullable=False)
    # Con qué se consulta a la fuente. Separado de `name_f` porque el nombre lo
    # controla quien publica: si se renombra, buscar por nombre duplica la fila.
    external_id_f = Column(String(200), nullable=True)
    # Cuándo terminó la última pasada limpia sobre el año en curso. No es un
    # cursor: qué se recolecta lo fija la ventana de `config`.
    last_update_f = Column(TIMESTAMP)

    red_social_1 = relationship("SocialMedia", back_populates="forum_n")
    thread_n = relationship("Thread", back_populates="forum_1")

class Thread(Base):
    """Item dentro de un foro: un video, un post, un hilo de discusión."""
    __tablename__ = "thread"
    __table_args__ = (
        UniqueConstraint("id_f", "external_id_t", name="ux_thread_externo"),
    )

    id_t = Column(Integer, primary_key=True, autoincrement=True)
    id_f = Column(Integer, ForeignKey("forum.id_f"), nullable=False)
    name_t = Column(String(200), nullable=False)
    # Mismo motivo que en `forum`: el título de un video lo cambia su autor.
    external_id_t = Column(String(200), nullable=True)
    # Lo último que dijo la fuente sobre el item: un conteo, una fecha de última
    # actividad, o NULL si no informa nada. Opaca —se compara por igualdad, no
    # se interpreta— porque cada red la reporta distinto.
    external_rev_t = Column(String(100), nullable=True)
    # Cuándo se publicó el item. No la usa la recolección; está porque con el
    # corpus filtrado por fecha de mensaje MIN(date_m) deja de aproximarla, y
    # las fuentes la dan gratis en la misma respuesta.
    date_t = Column(TIMESTAMP, nullable=True)
    # Cuándo el item quedó completo. Se BORRA al interrumpir: si quedara puesta,
    # uno a medio bajar se saltearía mientras su `external_rev_t` no se mueva.
    last_update_t = Column(TIMESTAMP)

    forum_1 = relationship("Forum", back_populates="thread_n")
    messages_n = relationship("Message", back_populates="thread_1")
    thread_dt = relationship("ThreadTopic", back_populates="thread_dt_t")

class Message(Base):
    __tablename__ = "messages"
    __table_args__ = (
        # Sin este índice, cualquier filtro por rango de fechas (como el
        # muestreo o las estadísticas por año) implica un escaneo completo
        # de la tabla. Es la tabla más grande del esquema, así que es donde
        # más impacta.
        Index("ix_messages_date_m", "date_m"),
        # Reconciliar acotado a la ventana: WHERE id_t = ? AND date_m entre
        # sus bordes. Con los índices sueltos son cientos de miles de filas.
        Index("ix_messages_thread_fecha", "id_t", "date_m"),
        # Sin esto, cualquier filtro o GROUP BY por idioma (el explorador de
        # umbral de `language_stats_app.py`, el endpoint
        Index("ix_messages_language_m", "language_m", "language_probability_m"),
        # El de arriba sirve mientras el filtro sea sólo idioma + probabilidad.
        # La vista de Idioma agrega SIEMPRE una franja de fechas, y ahí ese
        # índice deja de alcanzar: `date_m` no está adentro, así que MariaDB
        # tendría que ir a buscar cada fila para descartarla por fecha, y
        # termina prefiriendo `ix_messages_date_m` y filtrando el idioma fila
        # por fila.
        Index("ix_messages_language_fecha", "language_m", "date_m", "language_probability_m"),
    )

    id_m = Column(BigIntPK, primary_key=True, autoincrement=True)
    id_t = Column(Integer, ForeignKey("thread.id_t"), nullable=False)
    message_m = Column(mysql.TEXT(), nullable=False)
    date_m = Column(TIMESTAMP, nullable=False)
    language_m = Column(String(10))
    language_probability_m = Column(Float, nullable=True)

    thread_1 = relationship("Thread", back_populates="messages_n")
    messages_cleaned_n = relationship("MessageVersion", back_populates="messages_raw_1")
    message_dt = relationship("MessageTopic", back_populates="message_dt_m")

### PREPROCESSING BRANCH
class Preprocessing(Base):
    """Catálogo de pasos de preprocesamiento, versionados de a uno."""
    __tablename__ = "preprocessing"

    id_p = Column(Integer, primary_key=True, autoincrement=True)
    name_p = Column(String(100), nullable=False)
    # Cuándo se definió el paso. Es fijo: no se toca al aplicarlo.
    date_p = Column(TIMESTAMP)
    desc_p = Column(String(500))
    version_p = Column(String(20), nullable=False)
    # Parámetros que el paso necesita para correr. La lista de stopwords en sí
    # vive fuera de la base, en un archivo; acá va la referencia y su versión.
    params_p = Column(JSON(), nullable=True)

    pipeline_sequence_n = relationship("PipelineSequence", back_populates="preprocessing_1")

class PreprocessingPipeline(Base):
    """Composición nombrada de pasos. Es una definición, no una aplicación:
    el mismo pipeline se corre sobre distintos conjuntos de mensajes en
    distintos momentos, por eso la fecha de procesado vive en message_versions."""
    __tablename__ = "preprocessing_pipeline"

    id_pp = Column(Integer, primary_key=True, autoincrement=True)
    name_pp = Column(String(100), nullable=False)
    desc_pp = Column(String(500))

    pipeline_sequence_n = relationship("PipelineSequence", back_populates="preprocessing_pipeline_1")
    messages_clean_n = relationship("MessageVersion", back_populates="preprocessing_pipeline_1")
    run_n = relationship("Run", back_populates="preprocessing_pipeline_1")

class PipelineSequence(Base):
    """Qué pasos tiene un pipeline y en qué orden. Un mismo paso puede entrar en
    varios pipelines sin duplicar sus parámetros."""
    __tablename__ = "pipeline_sequence"

    id_p = Column(Integer, ForeignKey("preprocessing.id_p"), primary_key=True)
    id_pp = Column(Integer, ForeignKey("preprocessing_pipeline.id_pp"), primary_key=True)
    # `order` a secas es palabra reservada en SQL y habría que escaparla en cada
    # consulta.
    order_ps = Column(Integer, nullable=False)

    preprocessing_1 = relationship("Preprocessing", back_populates="pipeline_sequence_n")
    preprocessing_pipeline_1 = relationship("PreprocessingPipeline", back_populates="pipeline_sequence_n")

class MessageVersion(Base):
    __tablename__ = "message_versions"
    __table_args__ = (
        # La PK compuesta (id_m, id_pp) sólo sirve como índice para
        # búsquedas que arrancan por id_m; filtrar sólo por id_pp (ej.
        # "todos los mensajes procesados con este pipeline") o por rango
        # de fecha necesita su propio índice.
        Index("ix_message_versions_date_mv", "date_mv"),
    )

    id_m = Column(BigIntPK, ForeignKey("messages.id_m"), primary_key=True, nullable=False)
    id_pp = Column(Integer, ForeignKey("preprocessing_pipeline.id_pp"), primary_key=True, nullable=False)
    clean_message_mv = Column(mysql.TEXT())
    # Cuándo se procesó ESTE mensaje con ESTE pipeline. Va acá y no en el
    # pipeline porque el pipeline se aplica a distintos conjuntos en distintas
    # fechas: una sola fecha allá mentiría sobre los procesados antes.
    date_mv = Column(TIMESTAMP, nullable=False)

    messages_raw_1 = relationship("Message", back_populates="messages_cleaned_n")
    preprocessing_pipeline_1 = relationship("PreprocessingPipeline", back_populates="messages_clean_n")

### USERS
class User(Base):
    __tablename__ = "user"
    __table_args__ = (
        # El usuario de cada base se busca por nombre (el `USUARIO` del .env):
        # sin esto, dos altas del mismo nombre lo partirían en dos filas.
        UniqueConstraint("name_u", name="uq_user_name_u"),
    )

    id_u = Column(mysql.TINYINT(), primary_key=True, autoincrement=True)
    name_u = Column(String(100), nullable=False)

    runs_n = relationship("Run", back_populates="user_1")

### RUN TOPICS BRANCH
class Model(Base):
    """Modelo de tópicos con el que se corre un run. La forma de params_mdl
    depende de cada modelo."""
    __tablename__ = "model"

    id_mdl = Column(Integer, primary_key=True, autoincrement=True)
    name_mdl = Column(String(100), nullable=False)
    params_mdl = Column(JSON(), nullable=True)
    desc_mdl = Column(String(500))
    trainable_mdl = Column(mysql.BOOLEAN(), nullable=False, default=True)

    instances_n = relationship("ModelInstance", back_populates="model_1")

class ModelInstance(Base):
    """Instancia de un modelo. Si el modelo es entrenable, el run que la entrenó
    es aquel en `runs_n` con `is_training_r=True`. Los hiperparámetros específicos van en params_mi."""
    __tablename__ = "model_instance"

    id_mi = Column(Integer, primary_key=True, autoincrement=True)
    id_mdl = Column(Integer, ForeignKey("model.id_mdl"), nullable=False)
    name_mi = Column(String(100), nullable=False)
    params_mi = Column(JSON(), nullable=True)

    model_1 = relationship("Model", back_populates="instances_n")
    runs_n = relationship("Run", back_populates="model_instance_1")

    @property
    def training_run_1(self):
        """Retorna el Run que entrenó esta instancia (si existe)."""
        return next((r for r in self.runs_n if r.is_training_r), None)

    @property
    def execution_runs_n(self):
        """Retorna la lista de runs de inferencia/ejecución que usaron esta instancia."""
        return [r for r in self.runs_n if not r.is_training_r]

class Snapshot(Base):
    """Corte reproducible del corpus: los mensajes hasta `max_id_m_ss`.

    Corta por orden de inserción, no por fecha del mensaje; el rango de fechas va
    aparte en `run.params_r`. Reemplaza a la vieja base congelada.
    """
    __tablename__ = "snapshot"

    id_ss = Column(Integer, primary_key=True, autoincrement=True)
    name_ss = Column(String(100), nullable=False)
    max_id_m_ss = Column(BigInteger, nullable=False)
    desc_ss = Column(String(500))
    # Cuántos mensajes hay por debajo del corte. Se fija al crear el snapshot y
    # sólo lo baja `crud.borrar_mensajes`; un borrado por otro camino lo deja
    # mintiendo.
    msg_qtty_ss = Column(Integer)
    date_ss = Column(TIMESTAMP)

    run_n = relationship("Run", back_populates="snapshot_1")

class Run(Base):
    """Una ejecución de preprocesamiento o de modelado, y la cola de trabajo del
    orquestador: la API inserta en READY y el worker la levanta."""
    __tablename__ = "run"

    # id_r es la única PK (autoincrement) y por lo tanto identifica la
    # ejecución de forma unívoca. id_u es sólo un FK para saber quién la
    # corrió: NO forma parte de la PK.
    id_r = Column(Integer, primary_key=True, autoincrement=True)
    id_u = Column(mysql.TINYINT(), ForeignKey("user.id_u"))
    id_pp = Column(Integer, ForeignKey("preprocessing_pipeline.id_pp"), nullable=False)
    # Sin modelo = corrida de sólo preprocesamiento. No hay columna de tipo.
    id_mi = Column(Integer, ForeignKey("model_instance.id_mi"), nullable=True)
    is_training_r = Column(mysql.BOOLEAN(), nullable=False, default=False)
    # En NULL, el run corre contra todo lo que haya en la base.
    id_ss = Column(Integer, ForeignKey("snapshot.id_ss"), nullable=True)
    date_r = Column(TIMESTAMP)
    desc_r = Column(String(500))
    topic_qtty_r = Column(Integer)
    # Incluye el rango de fechas de mensajes a usar.
    params_r = Column(JSON(), nullable=True)
    status_r = Column(mysql.ENUM(*ESTADOS_JOB), nullable=False, server_default="READY")

    preprocessing_pipeline_1 = relationship("PreprocessingPipeline", back_populates="run_n")
    model_instance_1 = relationship("ModelInstance", back_populates="runs_n")
    user_1 = relationship("User", back_populates="runs_n")
    snapshot_1 = relationship("Snapshot", back_populates="run_n")
    dynamic_topics_n = relationship("DynamicTopic", back_populates="run_1")
    evaluation_n = relationship("Evaluation", back_populates="run_1")

class DynamicTopic(Base):
    """Un tópico descubierto por un run.

    Los tópicos pertenecen a un run (`id_r`), no al modelo: dos corridas del
    mismo modelo producen tópicos distintos aunque el algoritmo sea estático,
    porque cambian el corpus o la semilla. "Dinámico" acá no quiere decir que el
    tópico evolucione en el tiempo, sino que se crea con cada corrida.
    """
    __tablename__ = "dynamic_topics"
    __table_args__ = (
        # Un índice de tópico por run: es lo que permite mapear, sin depender del
        # orden de inserción, lo que devuelve el modelo con su `id_dt`.
        UniqueConstraint("id_r", "topic_idx_dt", name="uq_dynamic_topics_run_idx"),
    )

    id_dt = Column(Integer, primary_key=True, autoincrement=True)
    id_r = Column(Integer, ForeignKey("run.id_r"), nullable=False)
    # Nombre legible. Por defecto son las palabras clave unidas por comas, pero
    # puede ser cualquier cosa (una etiqueta editada a mano, la de un LLM).
    name_dt = Column(String(100))
    # Qué abarca el tópico, en texto libre. La escriben los modelos que la
    # generan (los LLM); en los demás queda NULL.
    description_dt = Column(mysql.TEXT(), nullable=True)
    # `[[palabra, peso], ...]` de mayor a menor peso. El peso es el que da el
    # modelo (P(w|z) en BTM, c-TF-IDF en BERTopic), no siempre una probabilidad.
    keywords_dt = Column(JSON(), nullable=True)
    # Índice del tópico dentro del modelo que lo produjo. En BERTopic el -1 es el
    # grupo de mensajes sin tópico.
    topic_idx_dt = Column(Integer, nullable=False)
    # Solo una marca informativa: qué hacer con estos tópicos (mostrarlos,
    # excluirlos de un gráfico o de una métrica) lo decide quien consulta.
    is_outlier_dt = Column(mysql.BOOLEAN(), nullable=False, server_default=text("0"))
    # No lleva id_u: el usuario que corrió el tópico se obtiene vía
    # run.id_u haciendo join por id_r. Repetirlo acá sería una columna
    # derivada/denormalizada sin necesidad

    run_1 = relationship("Run", back_populates="dynamic_topics_n")
    dt_thread = relationship("ThreadTopic", back_populates="thread_dt_dt")
    dt_message = relationship("MessageTopic", back_populates="message_dt_dt")

class ThreadTopic(Base):
    __tablename__ = "thread_dt"

    id_t = Column(Integer, ForeignKey("thread.id_t"), primary_key=True)
    id_dt = Column(Integer, ForeignKey("dynamic_topics.id_dt"), primary_key=True)
    probability_tdt = Column(Float)

    thread_dt_t = relationship("Thread", back_populates="thread_dt")
    thread_dt_dt = relationship("DynamicTopic", back_populates="dt_thread")

class MessageTopic(Base):
    __tablename__ = "message_dt"

    id_m = Column(BigIntPK, ForeignKey("messages.id_m"), primary_key=True)
    id_dt = Column(Integer, ForeignKey("dynamic_topics.id_dt"), primary_key=True)
    probability_mdt = Column(Float)

    message_dt_m = relationship("Message", back_populates="message_dt")
    message_dt_dt = relationship("DynamicTopic", back_populates="dt_message")

### EVALUATION BRANCH
class EvaluationMethod(Base):
    """Catálogo de métricas. Se implementan por código; acá va el nombre."""
    __tablename__ = "evaluation_method"

    id_em = Column(Integer, primary_key=True, autoincrement=True)
    name_em = Column(String(50), nullable=False)
    desc_em = Column(String(500))

    evaluation_n = relationship("Evaluation", back_populates="evaluation_method_1")

class Evaluation(Base):
    """Resultado de aplicar una métrica a un run.

    La PK compuesta implica una evaluación por método: reevaluar pisa la anterior.
    """
    __tablename__ = "evaluation"

    id_r = Column(Integer, ForeignKey("run.id_r"), primary_key=True)
    id_em = Column(Integer, ForeignKey("evaluation_method.id_em"), primary_key=True)
    status_ev = Column(mysql.ENUM(*ESTADOS_JOB), nullable=False, server_default="READY")
    results_ev = Column(JSON(), nullable=True)

    run_1 = relationship("Run", back_populates="evaluation_n")
    evaluation_method_1 = relationship("EvaluationMethod", back_populates="evaluation_n")

### IMPORTED RUNS
class ImportedRun(Base):
    """Ficha de un run de otra base: con qué se hizo y qué dieron sus
    evaluaciones.

    Sin claves foráneas a propósito. Quien importa no tiene el pipeline, la
    instancia entrenada ni los tópicos del run original, y sus ids no
    significan nada acá: todo eso viaja adentro de `ficha_ir`. Las columnas
    sueltas son sólo lo que hace falta para listar e identificar.
    """
    __tablename__ = "imported_run"
    __table_args__ = (
        # La identidad del run en su base de origen: reimportar la ficha (por
        # ejemplo, con una evaluación más) pisa la fila en vez de duplicarla.
        UniqueConstraint("author_ir", "origin_id_r_ir", "origin_date_ir",
                         name="uq_imported_run_origin"),
    )

    id_ir = Column(Integer, primary_key=True, autoincrement=True)
    # Texto y no FK a `user`: esa tabla es de quien corre en esta base.
    author_ir = Column(String(100), nullable=False)
    origin_id_r_ir = Column(Integer, nullable=False)
    # `date_r` del run original. Entra en la identidad porque `id_r` se repite
    # si el autor rearma su base.
    origin_date_ir = Column(TIMESTAMP, nullable=False)
    model_ir = Column(String(100))
    desc_ir = Column(String(500))
    # Cuándo se importó (o se reimportó) acá.
    date_ir = Column(TIMESTAMP, nullable=False)
    ficha_ir = Column(JSON(), nullable=False)