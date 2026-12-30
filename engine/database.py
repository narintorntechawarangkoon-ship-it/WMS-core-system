from __future__ import annotations

import os
import tomllib
from pathlib import Path
from typing import Any, Generator, Optional
from urllib.parse import urlparse

from sqlalchemy import Engine, event
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, create_engine

DEFAULT_DATABASE_URL = "sqlite:///./wms.db"
LOCAL_PG_HOSTS = {"localhost", "127.0.0.1", "::1"}

_engine: Optional[Engine] = None


def _read_streamlit_secrets_database_url(secrets_path: Optional[Path] = None) -> Optional[str]:
    candidates = [secrets_path] if secrets_path is not None else [
        Path.cwd() / ".streamlit" / "secrets.toml",
        Path(__file__).resolve().parents[1] / ".streamlit" / "secrets.toml",
    ]
    for path in candidates:
        if path is None or not path.is_file():
            continue
        try:
            with path.open("rb") as fh:
                data = tomllib.load(fh)
        except (OSError, tomllib.TOMLDecodeError):
            continue
        direct = data.get("DATABASE_URL")
        if isinstance(direct, str) and direct.strip():
            return direct.strip()
        db_section = data.get("database")
        if isinstance(db_section, dict):
            nested = db_section.get("url") or db_section.get("DATABASE_URL")
            if isinstance(nested, str) and nested.strip():
                return nested.strip()
    return None


def normalize_database_url(raw_url: str) -> str:
    cleaned = (raw_url or "").strip()
    if not cleaned:
        return DEFAULT_DATABASE_URL
    if cleaned.startswith("postgres://"):
        return "postgresql+psycopg://" + cleaned[len("postgres://"):]
    if cleaned.startswith("postgresql://"):
        return "postgresql+psycopg://" + cleaned[len("postgresql://"):]
    return cleaned


def get_database_url(
    database_url: Optional[str] = None,
    *,
    secrets_path: Optional[Path] = None,
) -> str:
    if database_url is not None and database_url.strip():
        return normalize_database_url(database_url)
    env_url = os.getenv("DATABASE_URL")
    if env_url and env_url.strip():
        return normalize_database_url(env_url)
    secrets_url = _read_streamlit_secrets_database_url(secrets_path=secrets_path)
    if secrets_url:
        return normalize_database_url(secrets_url)
    return DEFAULT_DATABASE_URL


def _configure_sqlite_connection(is_memory: bool):
    def _on_connect(dbapi_connection: Any, _connection_record: Any) -> None:
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.execute("PRAGMA busy_timeout=5000")
        if not is_memory:
            cursor.execute("PRAGMA journal_mode=WAL")
        cursor.close()

    return _on_connect


def _build_postgres_connect_args(normalized_url: str) -> dict[str, Any]:
    parsed = urlparse(normalized_url.replace("postgresql+psycopg://", "postgresql://", 1))
    query_lower = (parsed.query or "").lower()
    if "sslmode=" in query_lower:
        return {}
    explicit_sslmode = os.getenv("DB_SSLMODE")
    if explicit_sslmode and explicit_sslmode.strip():
        return {"sslmode": explicit_sslmode.strip()}
    hostname = (parsed.hostname or "").lower()
    if hostname and hostname not in LOCAL_PG_HOSTS:
        return {"sslmode": "require"}
    return {}


def create_db_engine(database_url: Optional[str] = None, echo: bool = False) -> Engine:
    url = get_database_url(database_url)
    kwargs: dict[str, Any] = {"echo": echo}
    is_sqlite = url.startswith("sqlite")
    is_memory = url in ("sqlite://", "sqlite:///:memory:")

    if is_sqlite:
        kwargs["connect_args"] = {"check_same_thread": False, "timeout": 30}
        if is_memory:
            kwargs["poolclass"] = StaticPool
    else:
        kwargs["pool_pre_ping"] = True
        kwargs["pool_recycle"] = 300
        pg_connect_args = _build_postgres_connect_args(url)
        if pg_connect_args:
            kwargs["connect_args"] = pg_connect_args

    db_engine = create_engine(url, **kwargs)
    if is_sqlite:
        event.listen(db_engine, "connect", _configure_sqlite_connection(is_memory))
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


def reset_database(
    reseed: bool = True,
    db_engine: Optional[Engine] = None,
) -> dict[str, int]:
    import engine.models  # noqa: F401

    target_engine = db_engine or get_engine()
    SQLModel.metadata.drop_all(target_engine)
    SQLModel.metadata.create_all(target_engine)
    if reseed:
        from engine.seed import seed_data

        with Session(target_engine) as session:
            return seed_data(session)
    return {"locations_created": 0, "items_created": 0}


def get_session(db_engine: Optional[Engine] = None) -> Generator[Session, None, None]:
    target_engine = db_engine or get_engine()
    with Session(target_engine) as session:
        yield session
