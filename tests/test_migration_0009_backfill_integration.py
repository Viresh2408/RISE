import importlib.util
import os
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text

pytestmark = pytest.mark.integration

DB_URL = os.getenv("DATABASE_URL", "postgresql://postgres:postgres@localhost:5432/rise_dev")

REASON = "Live PostgreSQL required for migration round-trip"


def _pg_live() -> bool:
    try:
        with create_engine(DB_URL, pool_pre_ping=True).connect() as c:
            c.execute(text("SELECT 1"))
        return True
    except Exception:
        return False


@pytest.fixture(scope="module", autouse=True)
def _require_live_pg():
    # Probe liveness at CALL time (fixture setup), never at import/collection, so
    # plain unit collection opens no socket and cannot hang on a firewalled host.
    if not _pg_live():
        pytest.skip(REASON)


def _migration_marker() -> str:
    """Read the durable backfill sentinel straight from the 0009 migration module
    so the post-downgrade count keys on `description`, not the (collision-prone) name."""
    repo_root = Path(__file__).resolve().parents[1]
    path = repo_root / "db" / "migrations" / "versions" / "0009_backfill_project_scope.py"
    spec = importlib.util.spec_from_file_location("mig_0009_int", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod._BACKFILL_MARKER


def test_0009_creates_one_legacy_project_per_tenant_and_repoints_rows():
    cfg = Config("alembic.ini")
    os.environ["MIGRATION_DATABASE_URL"] = DB_URL
    engine = create_engine(DB_URL)
    marker = _migration_marker()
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
            # Key the backfill count on the sentinel description, not the name.
            n = conn.execute(text(
                "SELECT count(*) FROM projects WHERE tenant_id = :t AND description = :m"),
                {"t": tid, "m": marker}).scalar_one()
            assert n == 1
            svc_pid = conn.execute(text("SELECT project_id FROM services WHERE id = :s"),
                                   {"s": sid}).scalar_one()
            inc_pid = conn.execute(text("SELECT project_id FROM incidents WHERE id = :i"),
                                   {"i": iid}).scalar_one()
            assert svc_pid is not None and inc_pid == svc_pid

        # Decoy: a REAL (non-backfill) project literally named 'Legacy' with NO
        # sentinel description, plus a service already pointing at it. The
        # sentinel-scoped downgrade must leave both completely untouched. Mirrors
        # the SQLite round-trip decoy in packages/rise-core/tests.
        with engine.begin() as conn:
            decoy_pid = conn.execute(text(
                "INSERT INTO projects (tenant_id, name, environment, status) "
                "VALUES (:t, 'Legacy', 'production', 'monitoring') RETURNING id"),
                {"t": tid}).scalar_one()
            decoy_sid = conn.execute(text(
                "INSERT INTO services (tenant_id, name, environment, project_id) "
                "VALUES (:t, 'legacy-named-svc', 'production', :p) RETURNING id"),
                {"t": tid, "p": decoy_pid}).scalar_one()

        command.downgrade(cfg, "0008_project_aggregate")
        with engine.connect() as conn:
            assert conn.execute(text("SELECT project_id FROM incidents WHERE id = :i"),
                                {"i": iid}).scalar_one() is None
            # Backfill projects reversed — keyed on the sentinel description. A
            # name-based count would be WRONG here: the decoy named 'Legacy' survives.
            assert conn.execute(text("SELECT count(*) FROM projects WHERE description = :m"),
                                {"m": marker}).scalar_one() == 0
            # The non-backfill 'Legacy' project and its row survive untouched.
            assert conn.execute(text(
                "SELECT count(*) FROM projects WHERE id = :p AND name = 'Legacy'"),
                {"p": decoy_pid}).scalar_one() == 1, "decoy 'Legacy' project must survive downgrade"
            assert conn.execute(text("SELECT project_id FROM services WHERE id = :s"),
                                {"s": decoy_sid}).scalar_one() == decoy_pid, \
                "decoy row's project_id must be unchanged by the sentinel-scoped downgrade"
    finally:
        # Leave the shared Postgres DB AT HEAD so sibling integration tests collected
        # after this one in the same process still have their schema. A downgrade-to-base
        # here DROPS ALL TABLES and breaks suite composability (later tests then fail with
        # relation "tenants" does not exist). The reversibility of 0009 is already
        # exercised above by the sentinel-scoped downgrade to 0008_project_aggregate.
        command.upgrade(cfg, "head")
        engine.dispose()
