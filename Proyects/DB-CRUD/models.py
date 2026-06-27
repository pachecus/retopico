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


class SocialMedia(Base):
    __tablename__ = "social_media"

    id_sm = Column(Integer, primary_key=True, autoincrement=True)
    name_sm = Column(String(20))

    forum_n = relationship("Forum", back_populates="red_social_1")


class Forum(Base):
    __tablename__ = "forum"

    id_f = Column(Integer, primary_key=True, autoincrement=True)
    id_sm = Column(Integer, ForeignKey("social_media.id_sm"))
    name_f = Column(String(200))
    last_update_f = Column(TIMESTAMP)

    red_social_1 = relationship("SocialMedia", back_populates="forum_n")
    thread_n = relationship("Thread", back_populates="forum_1")


class Thread(Base):
    __tablename__ = "thread"

    id_t = Column(Integer, primary_key=True, autoincrement=True)
    id_f = Column(Integer, ForeignKey("forum.id_f"))
    name_t = Column(String(200))
    last_update_t = Column(TIMESTAMP)

    forum_1 = relationship("Forum", back_populates="thread_n")
    messages_n = relationship("Message", back_populates="thread_1")


class Message(Base):
    __tablename__ = "messages"

    id_m = Column(BigIntPK, primary_key=True, autoincrement=True)
    id_t = Column(Integer, ForeignKey("thread.id_t"))
    message_m = Column(String(500))
    clean_message_m = Column(String(500))
    date_m = Column(TIMESTAMP)
    embedding = Column(mysql.LONGTEXT(charset='utf8mb4', collation='utf8mb4_bin'), nullable=True)
    # EMBEDDING: la columna original tiene un comentario "/* EMBEDDING */"
    # pero no define ninguna columna real. Si en el futuro agregás una
    # columna de embeddings, se hace vía migración de Alembic, no a mano.

    thread_1 = relationship("Thread", back_populates="messages_n")
    message_dt = relationship("MessageTopic", back_populates="message_dt_m")


class Run(Base):
    __tablename__ = "run"

    id_r = Column(Integer, primary_key=True, autoincrement=True)
    date_r = Column(TIMESTAMP)
    desc_r = Column(String(500))
    topic_qtty_r = Column(Integer)

    dynamic_topics_n = relationship("DynamicTopic", back_populates="run_1")


class DynamicTopic(Base):
    __tablename__ = "dynamic_topics"

    id_dt = Column(Integer, primary_key=True, autoincrement=True)
    id_r = Column(Integer, ForeignKey("run.id_r"))
    name_dt = Column(String(100))

    run_1 = relationship("Run", back_populates="dynamic_topics_n")
    dt_message = relationship("MessageTopic", back_populates="message_dt_dt")


class MessageTopic(Base):
    __tablename__ = "message_dt"

    id_m = Column(BigIntPK, ForeignKey("messages.id_m"), primary_key=True)
    id_dt = Column(Integer, ForeignKey("dynamic_topics.id_dt"), primary_key=True)
    probability_md = Column(Float)

    message_dt_m = relationship("Message", back_populates="message_dt")
    message_dt_dt = relationship("DynamicTopic", back_populates="dt_message")