"""
IMPORTANTE: estos modelos describen la base TAL COMO YA EXISTE.
No se debe correr nada que haga DROP/CREATE de estas tablas: la idea
es que Alembic, a partir de este punto, detecte que la base ya
coincide con estos modelos (con `alembic stamp head`) y de ahí en
adelante gestione los cambios futuros como migraciones incrementales.
"""

from sqlalchemy import (
    Column, Integer, BigInteger, String, Float, TIMESTAMP,
    ForeignKey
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
    service_s = Column(String(100), nullable=False)
    enabled_s = Column(mysql.BOOLEAN(), default=True)
    interval_time_s = Column(Integer)
    last_run_s = Column(TIMESTAMP, nullable=True)
    status_s = Column(String(20))

### SOCIAL MEDIA BRANCH
class SocialMedia(Base):
    __tablename__ = "social_media"

    id_sm = Column(Integer, primary_key=True, autoincrement=True)
    name_sm = Column(String(50), nullable=False)

    forum_n = relationship("Forum", back_populates="red_social_1")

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
    messages_cleaned_with_stopwords_n = relationship("MessageClean", back_populates="messages_raw_1")
    message_dt = relationship("MessageTopic", back_populates="message_dt_m")

### STOP WORDS BRANCH
class StopWords(Base):
    __tablename__ = "stop_words"

    id_sw = Column(Integer, primary_key=True, autoincrement=True)
    date_sw = Column(TIMESTAMP)
    desc_sw = Column(String(500))
    version_sw = Column(String(20), nullable=False)

    run_n = relationship("Run", back_populates="stop_words_1")
    messages_clean_n = relationship("MessageClean", back_populates="stop_words_1")

class MessageClean(Base):
    __tablename__ = "messages_clean"

    id_m = Column(BigIntPK, ForeignKey("messages.id_m"), primary_key=True, nullable=False)
    id_sw = Column(Integer, ForeignKey("stop_words.id_sw"), primary_key=True, nullable=False)
    clean_message_mc = Column(mysql.TEXT())
    # VECTOR(1024) no tiene soporte nativo en SQLAlchemy; usar workaround:
    # ESTE CAMPO DEBERIA SER UN JSON embedding = Column(mysql.VARCHAR(65535), nullable=True)  # placeholder hasta tener soporte

    messages_raw_1 = relationship("Message", back_populates="messages_cleaned_with_stopwords_n")
    stop_words_1 = relationship("StopWords", back_populates="messages_clean_n")

### RUN TOPICS BRANCH
class Run(Base):
    __tablename__ = "run"

    id_r = Column(Integer, primary_key=True, autoincrement=True)
    id_sw = Column(Integer, ForeignKey("stop_words.id_sw"), nullable=False)
    date_r = Column(TIMESTAMP)
    desc_r = Column(String(500))
    topic_qtty_r = Column(Integer)

    stop_words_1 = relationship("StopWords", back_populates="run_n")
    dynamic_topics_n = relationship("DynamicTopic", back_populates="run_1")

class DynamicTopic(Base):
    __tablename__ = "dynamic_topics"

    id_dt = Column(Integer, primary_key=True, autoincrement=True)
    id_r = Column(Integer, ForeignKey("run.id_r"), nullable=False)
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