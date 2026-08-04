"""
IMPORTANTE: estos modelos describen la base TAL COMO YA EXISTE.
No se debe correr nada que haga DROP/CREATE de estas tablas: la idea
es que Alembic, a partir de este punto, detecte que la base ya
coincide con estos modelos (con `alembic stamp head`) y de ahí en
adelante gestione los cambios futuros como migraciones incrementales.
"""

from sqlalchemy import (
    Column, Integer, BigInteger, String, Float, TIMESTAMP, Date, JSON,
    ForeignKey, ForeignKeyConstraint, Index
)
from sqlalchemy.dialects import mysql
from sqlalchemy.orm import relationship, declarative_base
from sqlalchemy.dialects.mysql import BIGINT as MYSQL_BIGINT

# BIGINT con autoincrement explícito: en MariaDB/MySQL funciona igual con
# BigInteger normal, pero algunos dialectos (ej. SQLite, usado en tests)
# necesitan esta variante para autoincrementar BIGINT correctamente.
BigIntPK = MYSQL_BIGINT().with_variant(Integer, "sqlite")

Base = declarative_base()

### ORQUESTRATOR
class Schedule(Base):
    __tablename__ = "schedule"

    id_schedule = Column(Integer, primary_key=True, autoincrement=True)
    # Una red social tiene un único schedule: UNIQUE, no parte de la PK
    # (id_schedule ya identifica la fila por sí solo).
    id_sm = Column(Integer, ForeignKey("social_media.id_sm"), nullable=False, unique=True)
    service_s = Column(String(100), nullable=False)
    enabled_s = Column(mysql.BOOLEAN(), default=True)
    window_start_time = Column(Date)
    last_run_s = Column(TIMESTAMP, nullable=True)
    status_s = Column(String(20))
    script_path = Column(String(200))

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

    id_m = Column(BigIntPK, primary_key=True, autoincrement=True)
    id_t = Column(Integer, ForeignKey("thread.id_t"), nullable=False)
    message_m = Column(mysql.TEXT(), nullable=False)
    date_m = Column(TIMESTAMP, nullable=False)
    language_m = Column(String(10))

    thread_1 = relationship("Thread", back_populates="messages_n")
    messages_cleaned_with_stopwords_n = relationship("MessageVersion", back_populates="messages_raw_1")
    message_dt = relationship("MessageTopic", back_populates="message_dt_m")

### STOP WORDS BRANCH
class StopWords(Base):
    __tablename__ = "stop_words"

    id_sw = Column(Integer, primary_key=True, autoincrement=True)
    date_sw = Column(TIMESTAMP)
    desc_sw = Column(String(500))
    version_sw = Column(String(20), nullable=False)

    run_n = relationship("Run", back_populates="stop_words_1")
    messages_clean_n = relationship("MessageVersion", back_populates="stop_words_1")

class MessageVersion(Base):
    __tablename__ = "message_versions"

    id_m = Column(BigIntPK, ForeignKey("messages.id_m"), primary_key=True, nullable=False)
    id_sw = Column(Integer, ForeignKey("stop_words.id_sw"), primary_key=True, nullable=False)
    clean_message = Column(mysql.TEXT())
    # Nullable a propósito: hay filas migradas (texto legacy) sin embedding
    # calculado todavía.
    embedding = Column(JSON(), nullable=True)

    messages_raw_1 = relationship("Message", back_populates="messages_cleaned_with_stopwords_n")
    stop_words_1 = relationship("StopWords", back_populates="messages_clean_n")

### USERS
class User(Base):
    __tablename__ = "user"

    id_u = Column(mysql.TINYINT(), primary_key=True, autoincrement=True)
    name_user = Column(String(100), nullable=False)

    runs_n = relationship("Run", back_populates="user_1")

### RUN TOPICS BRANCH
class Run(Base):
    __tablename__ = "run"

    # PK compuesta a propósito: un mismo id_r puede repetirse para varios
    # id_u (cada par es una ejecución independiente, con su propio
    # date_r/desc_r/topic_qtty_r/id_sw — no hay redundancia real entre
    # filas que comparten id_r).
    id_r = Column(Integer, primary_key=True, autoincrement=True)
    id_u = Column(mysql.TINYINT(), ForeignKey("user.id_u"), primary_key=True)
    id_sw = Column(Integer, ForeignKey("stop_words.id_sw"), nullable=False)
    date_r = Column(TIMESTAMP)
    desc_r = Column(String(500))
    topic_qtty_r = Column(Integer)

    stop_words_1 = relationship("StopWords", back_populates="run_n")
    user_1 = relationship("User", back_populates="runs_n")
    dynamic_topics_n = relationship("DynamicTopic", back_populates="run_1")

class DynamicTopic(Base):
    __tablename__ = "dynamic_topics"
    __table_args__ = (
        ForeignKeyConstraint(["id_r", "id_u"], ["run.id_r", "run.id_u"]),
        # InnoDB exige un índice sobre las columnas del FK compuesto. Si no se
        # declara acá, lo crea solo con un nombre inventado (id_r_2) y alembic
        # lo detecta como drift en cada base nueva.
        Index("ix_dynamic_topics_run", "id_r", "id_u"),
    )

    id_dt = Column(Integer, primary_key=True, autoincrement=True)
    # FK compuesto: id_r solo ya no identifica una corrida única (ver Run.id_u).
    id_r = Column(Integer, nullable=False)
    id_u = Column(mysql.TINYINT(), nullable=False)
    name_dt = Column(String(100))

    run_1 = relationship("Run", back_populates="dynamic_topics_n")
    dt_thread = relationship("ThreadTopic", back_populates="thread_dt_dt")
    dt_message = relationship("MessageTopic", back_populates="message_dt_dt")

class ThreadTopic(Base):
    __tablename__ = "thread_dt"

    id_t = Column(Integer, ForeignKey("thread.id_t"), primary_key=True)
    id_dt = Column(Integer, ForeignKey("dynamic_topics.id_dt"), primary_key=True)
    probability_td = Column(Float)

    thread_dt_t = relationship("Thread", back_populates="thread_dt")
    thread_dt_dt = relationship("DynamicTopic", back_populates="dt_thread")

class MessageTopic(Base):
    __tablename__ = "message_dt"

    id_m = Column(BigIntPK, ForeignKey("messages.id_m"), primary_key=True)
    id_dt = Column(Integer, ForeignKey("dynamic_topics.id_dt"), primary_key=True)
    probability_md = Column(Float)

    message_dt_m = relationship("Message", back_populates="message_dt")
    message_dt_dt = relationship("DynamicTopic", back_populates="dt_message")