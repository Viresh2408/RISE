import os
import uuid
import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

pytestmark = pytest.mark.integration

SUPERUSER_URL = os.getenv("DATABASE_URL", "postgresql://postgres:postgres@localhost:5432/rise_dev")
APP_USER_URL = os.getenv("APP_DATABASE_URL", "postgresql://rise_app:rise_app_pass@localhost:5432/rise_dev")

engine_super = create_engine(SUPERUSER_URL, pool_pre_ping=True)
engine_app = create_engine(APP_USER_URL, pool_pre_ping=True)
SessionSuper = sessionmaker(bind=engine_super, autoflush=False, autocommit=False)


REASON = "Live PostgreSQL + rise_app role required for RLS"


def _pg_live() -> bool:
    try:
        with engine_super.connect() as c:
            c.execute(text("SELECT 1"))
        return True
    except Exception:
        return False


@pytest.fixture(scope="module", autouse=True)
def _require_live_pg():
    # Probe liveness at CALL time (fixture setup), never at import/collection, so
    # plain unit collection opens no socket and cannot hang on a firewalled host.
    # create_engine() above is lazy; the only socket is _pg_live()'s .connect().
    if not _pg_live():
        pytest.skip(REASON)


def _seed_project(conn, tenant_name):
    tid = conn.execute(text("INSERT INTO tenants (name) VALUES (:n) RETURNING id"),
                       {"n": tenant_name}).scalar_one()
    pid = conn.execute(text(
        "INSERT INTO projects (tenant_id, name, environment, status) "
        "VALUES (:t, 'p', 'production', 'monitoring') RETURNING id"), {"t": tid}).scalar_one()
    return tid, pid


def test_cross_tenant_deployment_blocked_under_rls():
    with engine_super.begin() as conn:
        ta, pa = _seed_project(conn, f"T-A-{uuid.uuid4()}")
        tb, _pb = _seed_project(conn, f"T-B-{uuid.uuid4()}")
        conn.execute(text(
            "INSERT INTO deployments (tenant_id, project_id, version, status) "
            "VALUES (:t, :p, '1.0.0', 'succeeded')"), {"t": ta, "p": pa})

    with engine_app.connect() as conn:
        conn.execute(text("SELECT set_config('app.current_tenant_id', :t, false)"), {"t": str(tb)})
        assert conn.execute(text("SELECT count(*) FROM deployments")).scalar_one() == 0
        conn.execute(text("SELECT set_config('app.current_tenant_id', :t, false)"), {"t": str(ta)})
        assert conn.execute(text("SELECT count(*) FROM deployments")).scalar_one() == 1


def test_cross_project_query_helper_filters_within_tenant():
    # This test runs on the SUPERUSER engine, which BYPASSES RLS. It therefore
    # validates ONLY the `WHERE project_id = ...` filter applied by
    # project_scoped_query — NOT RLS composition. RLS enforcement (tenant
    # isolation under the rise_app role) is covered by
    # test_cross_tenant_deployment_blocked_under_rls above.
    import db.models as m
    from db.session import project_scoped_query
    with engine_super.begin() as conn:
        tid, p1 = _seed_project(conn, f"T-{uuid.uuid4()}")
        p2 = conn.execute(text(
            "INSERT INTO projects (tenant_id, name, environment, status) "
            "VALUES (:t, 'p2', 'production', 'monitoring') RETURNING id"), {"t": tid}).scalar_one()
        for pid, ver in [(p1, "1.0.0"), (p2, "2.0.0")]:
            conn.execute(text(
                "INSERT INTO deployments (tenant_id, project_id, version, status) "
                "VALUES (:t, :p, :v, 'succeeded')"), {"t": tid, "p": pid, "v": ver})

    session = SessionSuper()
    try:
        session.execute(text("SELECT set_config('app.current_tenant_id', :t, false)"), {"t": str(tid)})
        rows = session.execute(project_scoped_query(session, m.Deployment, p1)).scalars().all()
        assert [r.version for r in rows] == ["1.0.0"]
    finally:
        session.close()


def test_all_new_tables_have_rls_forced():
    new_tables = [
        "projects", "deployments", "compute_resources", "kubernetes_resources",
        "health_snapshots", "security_findings", "alert_rules", "alerts",
        "secrets", "notification_rules", "teams", "memberships",
    ]
    with engine_super.connect() as conn:
        for tbl in new_tables:
            row = conn.execute(text(
                "SELECT relrowsecurity, relforcerowsecurity FROM pg_class WHERE relname = :t"),
                {"t": tbl}).one()
            assert row == (True, True), f"{tbl} missing ENABLE/FORCE RLS"
            n = conn.execute(text("SELECT count(*) FROM pg_policies WHERE tablename = :t"),
                             {"t": tbl}).scalar_one()
            assert n >= 1, f"{tbl} has no RLS policy"


def test_migration_0008_0009_roundtrip_leaves_db_at_head():
    from alembic import command
    from alembic.config import Config
    os.environ["MIGRATION_DATABASE_URL"] = SUPERUSER_URL
    cfg = Config("alembic.ini")
    command.upgrade(cfg, "head")
    with engine_super.connect() as conn:
        assert conn.execute(text("SELECT to_regclass('public.projects')")).scalar_one() is not None
    # downgrade one revision past 0008 drops every new table + the project_id columns.
    command.downgrade(cfg, "0007_approval_intent")
    with engine_super.connect() as conn:
        assert conn.execute(text("SELECT to_regclass('public.projects')")).scalar_one() is None
    command.upgrade(cfg, "head")  # restore head so sibling integration tests see the schema
    with engine_super.connect() as conn:
        assert conn.execute(text("SELECT to_regclass('public.deployments')")).scalar_one() is not None

