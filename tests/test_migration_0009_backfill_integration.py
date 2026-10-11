import os
import uuid
import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text

pytestmark = pytest.mark.integration

DB_URL = os.getenv("DATABASE_URL", "postgresql://postgres:postgres@localhost:5432/rise_dev")


def _pg_live() -> bool:
    try:
        with create_engine(DB_URL, pool_pre_ping=True).connect() as c:
            c.execute(text("SELECT 1"))
        return True
    except Exception:
        return False


SKIP = not _pg_live()


@pytest.mark.skipif(SKIP, reason="Live PostgreSQL required for migration round-trip")
def test_0009_creates_one_legacy_project_per_tenant_and_repoints_rows():
    cfg = Config("alembic.ini")
    os.environ["MIGRATION_DATABASE_URL"] = DB_URL
    engine = create_engine(DB_URL)
    try:
        command.downgrade(cfg, "base")
        command.upgrade(cfg, "0008_project_aggregate")
        with engine.begin() as conn:
            tid = conn.execute(text(
                "INSERT INTO tenants (name) VALUES ('Backfill T') RETURNING id")).scalar_one()
            sid = conn.execute(text(
                "INSERT INTO services (tenant_id, name, environment) "
                "VALUES (:t, 'api', 'production') RETURNING id"), {"t": tid}).scalar_one()
            iid = conn.execute(text(
                "INSERT INTO incidents (tenant_id, title, status, severity) "
                "VALUES (:t, 'x', 'open', 'SEV2') RETURNING id"), {"t": tid}).scalar_one()

        command.upgrade(cfg, "0009_backfill_project_scope")
        with engine.connect() as conn:
            n = conn.execute(text(
                "SELECT count(*) FROM projects WHERE tenant_id = :t AND name = 'Legacy'"),
                {"t": tid}).scalar_one()
            assert n == 1
            svc_pid = conn.execute(text("SELECT project_id FROM services WHERE id = :s"),
                                   {"s": sid}).scalar_one()
            inc_pid = conn.execute(text("SELECT project_id FROM incidents WHERE id = :i"),
                                   {"i": iid}).scalar_one()
            assert svc_pid is not None and inc_pid == svc_pid

        command.downgrade(cfg, "0008_project_aggregate")
        with engine.connect() as conn:
            assert conn.execute(text("SELECT project_id FROM incidents WHERE id = :i"),
                                {"i": iid}).scalar_one() is None
            assert conn.execute(text("SELECT count(*) FROM projects WHERE name = 'Legacy'"),
                                ).scalar_one() == 0
    finally:
        command.downgrade(cfg, "base")
        engine.dispose()
