"""Behavioural proof that the composite (tenant_id, project_id) FK blocks a
cross-tenant project reference at the DATABASE level (WS-0 Task 7).

This is the REAL protection; the SQLite structural test only proves the
constraint is declared. SQLite does not enforce FKs by default, so enforcement
is verified here against live PostgreSQL (the Docker integration gate).

All inserts run on the SUPERUSER engine, which BYPASSES RLS, so the only thing
that can reject the cross-tenant row is the composite FK itself — not tenant
isolation (that is covered by tests/test_rls_project_scope.py).
"""

import os
import uuid

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import IntegrityError

pytestmark = pytest.mark.integration

SUPERUSER_URL = os.getenv("DATABASE_URL", "postgresql://postgres:postgres@localhost:5432/rise_dev")

engine_super = create_engine(SUPERUSER_URL, pool_pre_ping=True)

REASON = "Live PostgreSQL required for composite-FK enforcement"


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
    if not _pg_live():
        pytest.skip(REASON)


def _mk_tenant(conn, name):
    return conn.execute(text("INSERT INTO tenants (name) VALUES (:n) RETURNING id"),
                        {"n": name}).scalar_one()


def _mk_project(conn, tenant_id):
    return conn.execute(text(
        "INSERT INTO projects (tenant_id, name, environment, status) "
        "VALUES (:t, 'p', 'production', 'monitoring') RETURNING id"),
        {"t": tenant_id}).scalar_one()


def test_cross_tenant_deployment_rejected_by_composite_fk():
    with engine_super.begin() as conn:
        ta = _mk_tenant(conn, f"T-A-{uuid.uuid4()}")
        tb = _mk_tenant(conn, f"T-B-{uuid.uuid4()}")
        pa = _mk_project(conn, ta)

    # Positive control: the project's OWN tenant inserts cleanly.
    with engine_super.begin() as conn:
        conn.execute(text(
            "INSERT INTO deployments (tenant_id, project_id, version, status) "
            "VALUES (:t, :p, '1.0.0', 'succeeded')"), {"t": ta, "p": pa})

    # The violation: tenant B pointing at tenant A's project -> FK violation.
    with pytest.raises(IntegrityError):
        with engine_super.begin() as conn:
            conn.execute(text(
                "INSERT INTO deployments (tenant_id, project_id, version, status) "
                "VALUES (:t, :p, '2.0.0', 'succeeded')"), {"t": tb, "p": pa})


def test_cross_tenant_legacy_incident_rejected_but_null_allowed():
    """Legacy tables (project_id NULLABLE) get the same composite FK with SET NULL.
    MATCH SIMPLE means the check is skipped when project_id IS NULL, so a null row
    inserts cleanly while a cross-tenant non-null row is rejected."""
    with engine_super.begin() as conn:
        ta = _mk_tenant(conn, f"T-A-{uuid.uuid4()}")
        tb = _mk_tenant(conn, f"T-B-{uuid.uuid4()}")
        pa = _mk_project(conn, ta)

    # NULL project_id is always allowed (MATCH SIMPLE skips the FK check).
    with engine_super.begin() as conn:
        conn.execute(text(
            "INSERT INTO incidents (tenant_id, title, status, severity) "
            "VALUES (:t, 'x', 'open', 'SEV2')"), {"t": tb})

    # Cross-tenant non-null project_id is rejected.
    with pytest.raises(IntegrityError):
        with engine_super.begin() as conn:
            conn.execute(text(
                "INSERT INTO incidents (tenant_id, project_id, title, status, severity) "
                "VALUES (:t, :p, 'x', 'open', 'SEV2')"), {"t": tb, "p": pa})
