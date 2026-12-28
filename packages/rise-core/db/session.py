import os
import logging
import uuid
from contextlib import contextmanager
from typing import Any, Generator, Optional

from sqlalchemy import create_engine, event, text, select
from sqlalchemy.sql import Select
from sqlalchemy.engine import Engine, make_url
from sqlalchemy.orm import sessionmaker, Session
from sqlalchemy.pool import StaticPool

from db.runtime import allows_local_fallbacks

logger = logging.getLogger(__name__)

DATABASE_URL = os.getenv(
    "DATABASE_URL", "postgresql://postgres:postgres@localhost:5432/rise_dev"
)

def _init_engine() -> Engine:
    if not allows_local_fallbacks() and not DATABASE_URL.startswith("postgresql"):
        raise RuntimeError("DATABASE_UNAVAILABLE: non-local deployments require PostgreSQL")
    if "postgresql" in DATABASE_URL:
        try:
            # Scaled connection pool with auto-reconnect pre-ping & leak listener cleanup
            test_engine = create_engine(
                DATABASE_URL,
                pool_size=25,
                max_overflow=25,
                pool_pre_ping=True,
                pool_recycle=1800,
                isolation_level="READ COMMITTED",
                connect_args={"connect_timeout": 5},
            )
            with test_engine.connect() as conn:
                conn.execute(text("SELECT 1"))
            return test_engine
        except Exception as exc:
            if not allows_local_fallbacks():
                raise RuntimeError("DATABASE_UNAVAILABLE: PostgreSQL connection failed") from exc
            logger.warning("PostgreSQL on localhost:5432 not reachable (%s). Falling back to SQLite rise_dev.db", exc)
            sqlite_url = "sqlite:///./rise_dev.db"
            sqlite_engine = create_engine(sqlite_url, connect_args={"check_same_thread": False})
            try:
                from db.base import Base
                import db.models  # noqa: F401 — registers all tables in Base.metadata
                Base.metadata.create_all(bind=sqlite_engine)
                # Additive columns for pre-existing dev DBs (migration 0010
                # equivalent; create_all does not ALTER existing tables).
                from sqlalchemy import inspect as _inspect, text as _text
                _cols = {c["name"] for c in _inspect(sqlite_engine).get_columns("projects")} \
                    if _inspect(sqlite_engine).has_table("projects") else set()
                _missing = {
                    "monitoring_enabled": "BOOLEAN NOT NULL DEFAULT 1",
                    "last_commit_sha": "VARCHAR(64)",
                    "last_scan_status": "VARCHAR(50)",
                    "last_scan_at": "DATETIME",
                    "last_error": "TEXT",
                    "consecutive_failures": "INTEGER NOT NULL DEFAULT 0",
                    "next_scan_at": "DATETIME",
                }
                with sqlite_engine.begin() as _conn:
                    for _name, _ddl in _missing.items():
                        if _name not in _cols:
                            # nosemgrep: python.sqlalchemy.security.audit.avoid-sqlalchemy-text.avoid-sqlalchemy-text
                            _conn.execute(_text(f"ALTER TABLE projects ADD COLUMN {_name} {_ddl}"))
                # Migration 0011 equivalent: verification lifecycle columns for
                # pre-existing SQLite dev databases (create_all only covers NEW
                # tables, not ALTER on existing ones).
                _vr_cols = {c["name"] for c in _inspect(sqlite_engine).get_columns("verification_results")} \
                    if _inspect(sqlite_engine).has_table("verification_results") else set()
                _vr_missing = {
                    "lifecycle_state": "VARCHAR(50)",
                    "fix_completed_at": "DATETIME",
                    "commit_sha": "VARCHAR(64)",
                    "settle_deadline": "DATETIME",
                    "attempts": "INTEGER NOT NULL DEFAULT 1",
                }
                with sqlite_engine.begin() as _conn:
                    for _name, _ddl in _vr_missing.items():
                        if _name not in _vr_cols:
                            # nosemgrep: python.sqlalchemy.security.audit.avoid-sqlalchemy-text.avoid-sqlalchemy-text
                            _conn.execute(_text(
                                f"ALTER TABLE verification_results ADD COLUMN {_name} {_ddl}"))
            except Exception as e:
                logger.warning("Could not auto-create SQLite tables: %s", e)
            return sqlite_engine
    if DATABASE_URL.startswith("sqlite"):
        if make_url(DATABASE_URL).database in {None, "", ":memory:"}:
            return create_engine(
                DATABASE_URL, pool_pre_ping=True,
                connect_args={"check_same_thread": False}, poolclass=StaticPool,
            )
        return create_engine(
            DATABASE_URL, pool_pre_ping=True, connect_args={"check_same_thread": False},
        )
    return create_engine(DATABASE_URL, pool_pre_ping=True)


engine = _init_engine()
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


@event.listens_for(Session, "after_begin")
def _set_transaction_tenant(session, transaction, connection) -> None:
    """Re-apply transaction-local RLS context after every commit or rollback.

    SET LOCAL cannot leak a tenant into the next borrower of a pooled connection.
    Session.info survives commits, so subsequent transactions retain their scope.
    """
    tenant_id = session.info.get("tenant_id")
    if tenant_id and connection.dialect.name == "postgresql":
        connection.execute(
            text("SELECT set_config('app.current_tenant_id', :tenant_id, true)"),
            {"tenant_id": str(tenant_id)},
        )


def get_db() -> Generator[Session, None, None]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


@contextmanager
def tenant_session(tenant_id: str, db: Optional[Session] = None) -> Generator[Session, None, None]:
    """Scope each transaction, preserving or clearing a borrowed session's scope.

    A scoped session cannot be reassigned to another tenant. Transaction-local
    settings are restored when a previously unscoped session is borrowed.
    """
    scoped_tenant = str(uuid.UUID(str(tenant_id)))
    close_session = False
    if db is None:
        db = SessionLocal()
        close_session = True

    previous_tenant = db.info.get("tenant_id")
    if previous_tenant is not None and str(previous_tenant) != scoped_tenant:
        raise ValueError("Cannot change the tenant of an already scoped session")
    db.info["tenant_id"] = scoped_tenant
    try:
        if db.get_bind().dialect.name == "postgresql":
            db.execute(
                text("SELECT set_config('app.current_tenant_id', :tenant_id, true)"),
                {"tenant_id": scoped_tenant},
            )
        yield db
    except BaseException:
        db.rollback()
        raise
    finally:
        if previous_tenant is None:
            db.info.pop("tenant_id", None)
        else:
            db.info["tenant_id"] = previous_tenant
        if close_session:
            db.close()
        elif previous_tenant is None and db.in_transaction() and db.is_active and db.get_bind().dialect.name == "postgresql":
            db.execute(
                text("SELECT set_config('app.current_tenant_id', '', true)"),
            )


@contextmanager
def project_session(
    tenant_id: str, project_id: str, db: Optional[Session] = None
) -> Generator[Session, None, None]:
    """Scope a transaction to a tenant (RLS) AND stash the project for app-layer
    filtering. project_id is advisory metadata on session.info — tenant isolation
    stays DB-enforced via RLS; project isolation is enforced by project_scoped_query.
    """
    normalized_project = str(uuid.UUID(str(project_id)))
    with tenant_session(tenant_id, db) as session:
        previous_project = session.info.get("project_id")
        session.info["project_id"] = normalized_project
        try:
            yield session
        finally:
            if previous_project is None:
                session.info.pop("project_id", None)
            else:
                session.info["project_id"] = previous_project


def project_scoped_query(session: Session, model: type[Any], project_id: Any) -> Select:
    """Build a project-scoped SELECT. Caller must already be inside tenant_session/
    project_session so RLS scopes the tenant; this adds the project_id predicate.
    `model` is a caller-supplied ORM class exposing a `project_id` column (typed
    `type[Any]` so the column attribute is accessible on the dynamic class)."""
    return select(model).where(model.project_id == project_id)
