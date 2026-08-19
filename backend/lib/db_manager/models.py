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
    ForeignKey, ForeignKeyConstraint, Index, TIME
)
from sqlalchemy.dialects import mysql
from sqlalchemy.orm import relationship, declarative_base
from sqlalchemy.dialects.mysql import BIGINT as MYSQL_BIGINT

# BIGINT con autoincrement explícito: en MariaDB/MySQL funciona igual con
# BigInteger normal, pero algunos dialectos (ej. SQLite, usado en tests)
# necesitan esta variante para autoincrementar BIGINT correctamente.
BigIntPK = MYSQL_BIGINT().with_variant(Integer, "sqlite")

# Estados del ciclo de vida de un schedule. El orden importa: MariaDB guarda el
# ENUM como el índice de la posición declarada, así que un ORDER BY status_s
# ordena por este orden y no alfabéticamente.
ESTADOS_SCHEDULE = ("READY", "INITIATING", "RUNNING", "FINISHED", "PAUSED", "ERROR")

Base = declarative_base()

### ORQUESTRATOR
class Schedule(Base):
    __tablename__ = "schedule"

    id_schedule = Column(Integer, primary_key=True, autoincrement=True)
    # Una red social tiene un único schedule: UNIQUE, no parte de la PK
    # (id_schedule ya identifica la fila por sí solo). Con PK compuesta la
    # unicidad aplicaría al par y una red social podría tener varios schedules.
    id_sm = Column(Integer, ForeignKey("social_media.id_sm"), nullable=False, unique=True)
    service_s = Column(String(100), nullable=False)
    enabled_s = Column(mysql.BOOLEAN(), default=True)
    window_start_time_s = Column(TIME, nullable=False)
    last_run_s = Column(TIMESTAMP, nullable=True)
    status_s = Column(mysql.ENUM(*ESTADOS_SCHEDULE))
    # Motivo del último fallo. PAUSED se solapa con enabled_s a propósito: esa
    # coherencia la garantiza la API, no la base.
    last_error_s = Column(String(500))

    red_social_1 = relationship("SocialMedia", back_populates="schedule_1")

### SOCIAL MEDIA BRANCH
class SocialMedia(Base):
    __tablename__ = "social_media"

    id_sm = Column(Integer, primary_key=True, autoincrement=True)
    name_sm = Column(String(50), nullable=False)

    forum_n = relationship("Forum", back_populates="red_social_1")
    schedule_1 = relationship("Schedule", back_populates="red_social_1", uselist=False)

class Forum(Base):
    __tablename__ = "forum"

    id_f = Column(Integer, primary_key=True, autoincrement=True)
    id_sm = Column(Integer, ForeignKey("social_media.id_sm"), nullable=False)
    name_f = Column(String(200), nullable=False)
    last_update_f = Column(TIMESTAMP)

    red_social_1 = relationship("SocialMedia", back_populates="forum_n")
    thread_n = relationship("Thread", back_populates="forum_1")

class Thread(Base):
    __tablename__ = "thread"

    id_t = Column(Integer, primary_key=True, autoincrement=True)
    id_f = Column(Integer, ForeignKey("forum.id_f"), nullable=False)
    name_t = Column(String(200), nullable=False)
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
        # id_t es FK pero no forma parte de la PK de messages, así que sin
        # este índice cualquier join/filtro por thread (traer todos los
        # mensajes de un thread) escanea la tabla completa.
        Index("ix_messages_id_t", "id_t"),
    )

    id_m = Column(BigIntPK, primary_key=True, autoincrement=True)
    id_t = Column(Integer, ForeignKey("thread.id_t"), nullable=False)
    message_m = Column(mysql.TEXT(), nullable=False)
    date_m = Column(TIMESTAMP, nullable=False)
    language_m = Column(String(10))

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
        Index("ix_message_versions_id_pp", "id_pp"),
    )

    id_m = Column(BigIntPK, ForeignKey("messages.id_m"), primary_key=True, nullable=False)
    id_pp = Column(Integer, ForeignKey("preprocessing_pipeline.id_pp"), primary_key=True, nullable=False)
    clean_message_mv = Column(mysql.TEXT())
    # Nullable a propósito: hay filas migradas (texto legacy) sin embedding
    # calculado todavía.
    embedding_mv = Column(JSON(), nullable=True)
    # Cuándo se procesó ESTE mensaje con ESTE pipeline. Va acá y no en el
    # pipeline porque el pipeline se aplica a distintos conjuntos en distintas
    # fechas: una sola fecha allá mentiría sobre los procesados antes.
    date_mv = Column(TIMESTAMP, nullable=False)

    messages_raw_1 = relationship("Message", back_populates="messages_cleaned_n")
    preprocessing_pipeline_1 = relationship("PreprocessingPipeline", back_populates="messages_clean_n")

### USERS
class User(Base):
    __tablename__ = "user"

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

    run_n = relationship("Run", back_populates="model_1")

class Run(Base):
    __tablename__ = "run"

    # id_r es la única PK (autoincrement) y por lo tanto identifica la
    # ejecución de forma unívoca. id_u es sólo un FK para saber quién la
    # corrió: NO forma parte de la PK.
    id_r = Column(Integer, primary_key=True, autoincrement=True)
    id_u = Column(mysql.TINYINT(), ForeignKey("user.id_u"))
    id_pp = Column(Integer, ForeignKey("preprocessing_pipeline.id_pp"), nullable=False)
    id_mdl = Column(Integer, ForeignKey("model.id_mdl"), nullable=False)
    date_r = Column(TIMESTAMP)
    desc_r = Column(String(500))
    topic_qtty_r = Column(Integer)

    preprocessing_pipeline_1 = relationship("PreprocessingPipeline", back_populates="run_n")
    model_1 = relationship("Model", back_populates="run_n")
    user_1 = relationship("User", back_populates="runs_n")
    dynamic_topics_n = relationship("DynamicTopic", back_populates="run_1")

class DynamicTopic(Base):
    __tablename__ = "dynamic_topics"
    __table_args__ = (
        Index("ix_dynamic_topics_run", "id_r"),
    )

    id_dt = Column(Integer, primary_key=True, autoincrement=True)
    id_r = Column(Integer, ForeignKey("run.id_r"), nullable=False)
    name_dt = Column(String(100))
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
    __table_args__ = (
        # Mismo caso que message_versions: la PK compuesta (id_m, id_dt)
        # no sirve para filtrar sólo por id_dt (ej. "todos los mensajes
        # de este tópico dinámico").
        Index("ix_message_dt_id_dt", "id_dt"),
    )

    id_m = Column(BigIntPK, ForeignKey("messages.id_m"), primary_key=True)
    id_dt = Column(Integer, ForeignKey("dynamic_topics.id_dt"), primary_key=True)
    probability_mdt = Column(Float)

    message_dt_m = relationship("Message", back_populates="message_dt")
    message_dt_dt = relationship("DynamicTopic", back_populates="dt_message")