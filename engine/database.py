from __future__ import annotations

import os
from typing import Any, Generator, Optional

from sqlalchemy import Engine, event
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, create_engine

DEFAULT_DATABASE_URL = "sqlite:///./wms.db"

_engine: Optional[Engine] = None


def get_database_url(database_url: Optional[str] = None) -> str:
    return database_url or os.getenv("DATABASE_URL", DEFAULT_DATABASE_URL)


def _enable_sqlite_foreign_keys(dbapi_connection: Any, _connection_record: Any) -> None:
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA foreign_keys=ON")
    cursor.close()


def create_db_engine(database_url: Optional[str] = None, echo: bool = False) -> Engine:
    url = get_database_url(database_url)
    kwargs: dict[str, Any] = {"echo": echo}

    if url.startswith("sqlite"):
        kwargs["connect_args"] = {"check_same_thread": False}
        if url in ("sqlite://", "sqlite:///:memory:"):
            kwargs["poolclass"] = StaticPool
    else:
        kwargs["pool_pre_ping"] = True

    db_engine = create_engine(url, **kwargs)
    if url.startswith("sqlite"):
        event.listen(db_engine, "connect", _enable_sqlite_foreign_keys)
    return db_engine


def get_engine() -> Engine:
    global _engine
    if _engine is None:
        _engine = create_db_engine()
    return _engine


def reset_engine() -> None:
    global _engine
    if _engine is not None:
        _engine.dispose()
    _engine = None


def init_db(db_engine: Optional[Engine] = None) -> Engine:
    import engine.models  # noqa: F401

    target_engine = db_engine or get_engine()
    SQLModel.metadata.create_all(target_engine)
    return target_engine


def get_session(db_engine: Optional[Engine] = None) -> Generator[Session, None, None]:
    target_engine = db_engine or get_engine()
    with Session(target_engine) as session:
        yield session
