from datetime import datetime, timezone
from functools import lru_cache

from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from .config import get_settings


@lru_cache
def engine():
    return create_engine(get_settings().sqlalchemy_url, pool_pre_ping=True, pool_size=5, max_overflow=10,
                         connect_args={"options": "-c timezone=UTC"})


def new_session() -> Session:
    return sessionmaker(engine(), expire_on_commit=False)()


def get_db():
    with new_session() as db:
        yield db


def utcnow() -> datetime:
    return datetime.now(timezone.utc)
