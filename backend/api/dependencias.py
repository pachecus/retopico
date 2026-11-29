"""Lo que los endpoints piden por `Depends`."""

from lib.db_manager.database import get_session


def get_db():
    session = next(get_session())
    try:
        yield session
    finally:
        session.close()
