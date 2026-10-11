import uuid
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from db.base import Base
import db.models as m


@pytest.fixture
def session():
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    Base.metadata.create_all(bind=engine)
    maker = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    s = maker()
    try:
        yield s
    finally:
        s.close()
        engine.dispose()


@pytest.fixture
def project(session):
    tenant = m.Tenant(name="Acme")
    session.add(tenant)
    session.flush()
    proj = m.Project(tenant_id=tenant.id, name="checkout", environment="production", status="monitoring")
    session.add(proj)
    session.flush()
    return proj


def test_deployment_and_health_snapshot_roundtrip(session: Session, project):
    dep = m.Deployment(
        tenant_id=project.tenant_id, project_id=project.id, version="1.4.2",
        commit_sha="abc123", author="alice", status="succeeded", changed_files=["app/x.py"],
    )
    snap = m.HealthSnapshot(
        tenant_id=project.tenant_id, project_id=project.id, service_id=None,
        status="degraded", summary={"error_rate": 0.07},
    )
    session.add_all([dep, snap])
    session.flush()
    assert session.get(m.Deployment, dep.id).changed_files == ["app/x.py"]
    assert session.get(m.HealthSnapshot, snap.id).status == "degraded"


def test_compute_and_k8s_metadata_column_name(session: Session, project):
    # `metadata` is reserved on DeclarativeBase; it must be a DB column named
    # "metadata" exposed via the Python attribute `resource_metadata`.
    assert "metadata" in m.ComputeResource.__table__.columns
    assert "metadata" in m.KubernetesResource.__table__.columns
    cr = m.ComputeResource(
        tenant_id=project.tenant_id, project_id=project.id, kind="container",
        name="api-pod", status="running", resource_metadata={"image": "api:1.4.2"},
    )
    kr = m.KubernetesResource(
        tenant_id=project.tenant_id, project_id=project.id, kind="pod",
        name="api-pod-xyz", status="Running", resource_metadata={"ns": "default"},
    )
    session.add_all([cr, kr])
    session.flush()
    assert session.get(m.ComputeResource, cr.id).resource_metadata == {"image": "api:1.4.2"}
    assert session.get(m.KubernetesResource, kr.id).resource_metadata == {"ns": "default"}


def test_security_finding_roundtrip(session: Session, project):
    sf = m.SecurityFinding(
        tenant_id=project.tenant_id, project_id=project.id, severity="high",
        package="requests", cve="CVE-2024-1234", runtime_impact="reachable in request path",
    )
    session.add(sf)
    session.flush()
    assert session.get(m.SecurityFinding, sf.id).cve == "CVE-2024-1234"


def test_health_status_dto_allows_unavailable():
    from schemas.monitoring import HealthSnapshotDTO
    dto = HealthSnapshotDTO(
        id=str(uuid.uuid4()), project_id=str(uuid.uuid4()), service_id=None,
        status="unavailable", summary={}, captured_at="2026-10-11T00:00:00Z",
    )
    assert dto.status == "unavailable"
