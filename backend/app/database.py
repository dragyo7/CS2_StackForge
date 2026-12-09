from __future__ import annotations

import contextlib
from collections.abc import Callable, Generator
from typing import Any
from sqlalchemy import create_engine, event
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.config import get_settings, normalize_database_url


class Base(DeclarativeBase):
    pass


def build_engine(database_url: str | None = None):
    url = normalize_database_url(database_url or get_settings().database_url)
    if url.startswith("sqlite"):
        engine = create_engine(url, connect_args={"check_same_thread": False}, future=True)

        @event.listens_for(engine, "connect")
        def _set_sqlite_pragma(dbapi_connection, _connection_record):
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.close()

        return engine
    return create_engine(url, pool_pre_ping=True, pool_recycle=300, future=True)


engine = build_engine()
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)


def get_db() -> Generator[Session, None, None]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


@contextlib.contextmanager
def request_db_session(request: Any | None = None) -> Generator[Session, None, None]:
    """Opens a short-lived Session honoring FastAPI dependency overrides for tests."""
    provider = None
    if request is not None and getattr(request, "app", None) is not None:
        provider = request.app.dependency_overrides.get(get_db)
    gen = provider() if provider is not None else get_db()
    db = next(gen)
    try:
        yield db
    finally:
        try:
            next(gen)
        except StopIteration:
            pass
        except Exception:
            gen.close()


@contextlib.contextmanager
def open_session_scope(
    db: Session | None = None,
    session_factory: Callable[[], contextlib.AbstractContextManager[Session]] | None = None,
) -> Generator[Session, None, None]:
    """Uses an explicit short-lived session_factory when supplied, or caller Session / SessionLocal."""
    if session_factory is not None:
        with session_factory() as session:
            yield session
        return
    if db is not None:
        yield db
        return
    with SessionLocal() as session:
        yield session


def get_session_factory() -> sessionmaker:
    """Session factory for background jobs (overridable in tests alongside get_db)."""
    return SessionLocal
