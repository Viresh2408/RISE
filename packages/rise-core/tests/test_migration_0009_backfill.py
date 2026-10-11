import importlib.util
import uuid
from pathlib import Path

from sqlalchemy import create_engine, text

from db.base import Base
import db.models  # noqa: F401 — registers all tables in Base.metadata


def _load():
    repo_root = Path(__file__).resolve().parents[3]
    path = repo_root / "db" / "migrations" / "versions" / "0009_backfill_project_scope.py"
    spec = importlib.util.spec_from_file_location("mig_0009", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_0009_revision_chain_and_legacy_name():
    mod = _load()
    assert mod.revision == "0009_backfill_project_scope"
    assert mod.down_revision == "0008_project_aggregate"
    assert mod.LEGACY_PROJECT_NAME == "Legacy"


def test_0009_backfill_round_trip_on_sqlite():
    """Exercise the data backfill on the SQLite unit path (db/session.py fallback).

    conftest.py patches JSONB->JSON / UUID->TEXT and strips gen_random_uuid()
    server defaults, so Base.metadata.create_all mirrors the migrated schema.
    The migration's data ops are invoked through its bind-taking helpers, which
    take the SQLite branch here; heavy Postgres-only assertions live in the
    -m integration round-trip test.
    """
    mod = _load()
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(bind=engine)

    tenant_with_rows = str(uuid.uuid4())
    tenant_empty = str(uuid.uuid4())
    svc_id = str(uuid.uuid4())
    inc_id = str(uuid.uuid4())
    rem_id = str(uuid.uuid4())
    decoy_pid = str(uuid.uuid4())
    decoy_svc_id = str(uuid.uuid4())

    with engine.begin() as conn:
        conn.execute(text("INSERT INTO tenants (id, name) VALUES (:i, 'With Rows')"),
                     {"i": tenant_with_rows})
        conn.execute(text("INSERT INTO tenants (id, name) VALUES (:i, 'Empty')"),
                     {"i": tenant_empty})
        conn.execute(
            text("INSERT INTO services (id, tenant_id, name, environment) "
                 "VALUES (:i, :t, 'api', 'production')"),
            {"i": svc_id, "t": tenant_with_rows},
        )
        conn.execute(
            text("INSERT INTO incidents (id, tenant_id, title, status, severity) "
                 "VALUES (:i, :t, 'boom', 'open', 'SEV2')"),
            {"i": inc_id, "t": tenant_with_rows},
        )
        conn.execute(
            text("INSERT INTO remediation_actions "
                 "(id, tenant_id, incident_id, action_type, action_plan, risk_tier, status) "
                 "VALUES (:i, :t, :inc, 'restart', '{}', 'low', 'pending')"),
            {"i": rem_id, "t": tenant_with_rows, "inc": inc_id},
        )
        # Decoy: a REAL (non-backfill) project literally named "Legacy" with NO
        # sentinel description, plus a service already pointing at it. Downgrade
        # must leave both completely untouched.
        conn.execute(
            text("INSERT INTO projects "
                 "(id, tenant_id, name, environment, status, tags, deploy_config, "
                 " runtime_config, health_config) "
                 "VALUES (:p, :t, 'Legacy', 'production', 'active', '[]', '{}', '{}', '{}')"),
            {"p": decoy_pid, "t": tenant_with_rows},
        )
        conn.execute(
            text("INSERT INTO services (id, tenant_id, name, environment, project_id) "
                 "VALUES (:i, :t, 'legacy-named-svc', 'production', :p)"),
            {"i": decoy_svc_id, "t": tenant_with_rows, "p": decoy_pid},
        )

    # --- upgrade: one backfill project per tenant, scoped rows repointed ---
    with engine.begin() as conn:
        mod._backfill_upgrade(conn)

    marker = mod._BACKFILL_MARKER
    with engine.connect() as conn:
        for tid in (tenant_with_rows, tenant_empty):
            n = conn.execute(
                text("SELECT count(*) FROM projects WHERE tenant_id = :t AND description = :m"),
                {"t": tid, "m": marker},
            ).scalar_one()
            assert n == 1, f"tenant {tid} should have exactly one backfill project, got {n}"

        legacy_pid = conn.execute(
            text("SELECT id FROM projects WHERE tenant_id = :t AND description = :m"),
            {"t": tenant_with_rows, "m": marker},
        ).scalar_one()
        assert legacy_pid != decoy_pid
        for tbl, rid in (("services", svc_id), ("incidents", inc_id),
                         ("remediation_actions", rem_id)):
            pid = conn.execute(
                text(f"SELECT project_id FROM {tbl} WHERE id = :i"), {"i": rid}
            ).scalar_one()
            assert pid == legacy_pid, f"{tbl} row not repointed to backfill project"
        # The decoy row was already (non-NULL) pointed at the real project; the
        # NULL-only upgrade must not touch it.
        assert conn.execute(
            text("SELECT project_id FROM services WHERE id = :i"), {"i": decoy_svc_id}
        ).scalar_one() == decoy_pid

    # --- downgrade: ONLY sentinel-stamped projects reversed; decoy untouched ---
    with engine.begin() as conn:
        mod._backfill_downgrade(conn)

    with engine.connect() as conn:
        for tbl, rid in (("services", svc_id), ("incidents", inc_id),
                         ("remediation_actions", rem_id)):
            pid = conn.execute(
                text(f"SELECT project_id FROM {tbl} WHERE id = :i"), {"i": rid}
            ).scalar_one()
            assert pid is None, f"{tbl} project_id not cleared on downgrade"
        remaining = conn.execute(
            text("SELECT count(*) FROM projects WHERE description = :m"), {"m": marker}
        ).scalar_one()
        assert remaining == 0
        # The real project named "Legacy" (no sentinel) and its row survive.
        assert conn.execute(
            text("SELECT count(*) FROM projects WHERE id = :p AND name = 'Legacy'"),
            {"p": decoy_pid},
        ).scalar_one() == 1, "non-backfill 'Legacy' project must survive downgrade"
        assert conn.execute(
            text("SELECT project_id FROM services WHERE id = :i"), {"i": decoy_svc_id}
        ).scalar_one() == decoy_pid, "non-backfill row's project_id must be unchanged"

    engine.dispose()
