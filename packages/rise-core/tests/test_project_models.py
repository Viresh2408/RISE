import uuid
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from db.base import Base
import db.models as m


@pytest.fixture
def session():
    # conftest.py (repo root) registers @compiles(JSONB/UUID, "sqlite") and strips
    # gen_random_uuid() server defaults, so create_all succeeds on SQLite.
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    Base.metadata.create_all(bind=engine)
    maker = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    s = maker()
    try:
        yield s
    finally:
        s.close()
        engine.dispose()


def test_project_row_roundtrips_on_sqlite(session: Session):
    tenant = m.Tenant(name="Acme")
    session.add(tenant)
    session.flush()
    proj = m.Project(
        tenant_id=tenant.id, name="checkout", environment="production",
        status="onboarding", tags=["payments"],
        deploy_config={}, runtime_config={}, health_config={},
    )
    session.add(proj)
    session.flush()
    assert isinstance(proj.id, uuid.UUID)
    got = session.get(m.Project, proj.id)
    assert got.name == "checkout"
    assert got.tenant_id == tenant.id
    assert got.status == "onboarding"
    assert got.tags == ["payments"]


def test_incident_project_id_is_nullable_and_settable(session: Session):
    tenant = m.Tenant(name="Acme")
    session.add(tenant)
    session.flush()
    inc = m.Incident(tenant_id=tenant.id, title="x", status="open", severity="SEV2")
    session.add(inc)
    session.flush()
    assert inc.project_id is None  # additive: existing rows need no project
    proj = m.Project(tenant_id=tenant.id, name="p", environment="production", status="onboarding")
    session.add(proj)
    session.flush()
    inc.project_id = proj.id
    session.flush()
    assert session.get(m.Incident, inc.id).project_id == proj.id


def test_project_scoped_query_filters_by_project(session: Session):
    from db.session import project_scoped_query
    tenant = m.Tenant(name="Acme")
    session.add(tenant)
    session.flush()
    p1 = m.Project(tenant_id=tenant.id, name="p1", environment="production", status="monitoring")
    p2 = m.Project(tenant_id=tenant.id, name="p2", environment="production", status="monitoring")
    session.add_all([p1, p2])
    session.flush()
    i1 = m.Incident(tenant_id=tenant.id, project_id=p1.id, title="a", status="open", severity="SEV2")
    i2 = m.Incident(tenant_id=tenant.id, project_id=p2.id, title="b", status="open", severity="SEV2")
    session.add_all([i1, i2])
    session.flush()
    rows = session.execute(project_scoped_query(session, m.Incident, p1.id)).scalars().all()
    assert [r.title for r in rows] == ["a"]


def test_project_session_stashes_project_id(session: Session):
    from db.session import project_session
    tid, pid = str(uuid.uuid4()), str(uuid.uuid4())
    with project_session(tid, pid, db=session) as s:
        assert s.info["project_id"] == pid
        assert s.info["tenant_id"] == tid
    assert "project_id" not in session.info


def test_migration_0008_declares_projects_slice():
    import importlib.util
    from pathlib import Path
    # repo root = three parents up from packages/rise-core/tests/<thisfile>
    repo_root = Path(__file__).resolve().parents[3]
    path = repo_root / "db" / "migrations" / "versions" / "0008_project_aggregate.py"
    spec = importlib.util.spec_from_file_location("mig_0008", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert mod.revision == "0008_project_aggregate"
    assert mod.down_revision == "0007_approval_intent"
    assert "projects" in mod.NEW_TABLES
