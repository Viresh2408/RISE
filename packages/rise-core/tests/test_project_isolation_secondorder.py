import uuid
import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session, sessionmaker

from db.base import Base
import db.models as m
from topology.blast_radius import blast_radius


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


def _tenant_with_project(session, tenant_name):
    t = m.Tenant(name=tenant_name)
    session.add(t)
    session.flush()
    p = m.Project(tenant_id=t.id, name="Legacy", environment="production", status="monitoring")
    session.add(p)
    session.flush()
    return t, p


def test_blast_radius_stays_within_tenant_with_project_present(session: Session):
    # A Project now sits between tenant and service; blast-radius must still be
    # scoped by tenant_id only (never leak the other tenant's dependents).
    ta, pa = _tenant_with_project(session, "T-A")
    tb, pb = _tenant_with_project(session, "T-B")
    shared = str(uuid.uuid4())  # colliding depended-on id across tenants
    a_dep, b_dep = str(uuid.uuid4()), str(uuid.uuid4())
    for (t, p, svc) in [(ta, pa, a_dep), (tb, pb, b_dep)]:
        session.add(m.Service(id=uuid.UUID(svc), tenant_id=t.id, project_id=p.id,
                              name="svc", environment="production"))
    session.flush()
    # Edges are inserted via raw SQL (the convention in test_migration_0009_backfill.py):
    # the ORM bind processor for postgresql.UUID columns requires uuid.UUID objects and,
    # on SQLite, stores them dash-less (value.hex), which would not match the dashed-string
    # ids blast_radius reads back via raw SELECT. Raw text() inserts round-trip the dashed
    # strings end-to-end so the identity comparison below holds.
    for (t, dep) in [(ta, a_dep), (tb, b_dep)]:
        session.execute(text(
            "INSERT INTO service_dependencies (id, tenant_id, service_id, depends_on_service_id) "
            "VALUES (:i, :t, :s, :d)"),
            {"i": str(uuid.uuid4()), "t": str(t.id), "s": dep, "d": shared})
    session.flush()

    res_a = blast_radius(shared, session=session, tenant_id=str(ta.id))
    assert res_a.affected_services == (a_dep,)
    assert b_dep not in res_a.affected_services


def test_audit_hash_chain_stays_per_tenant_with_projects(session: Session):
    ta, _ = _tenant_with_project(session, "T-A")
    tb, _ = _tenant_with_project(session, "T-B")
    for i in range(3):
        m.create_audit_event(session, ta.id, actor="a", action=f"act_{i}")
        session.commit()
    for i in range(2):
        m.create_audit_event(session, tb.id, actor="b", action=f"act_{i}")
        session.commit()
    ok_a, bad_a, _ = m.verify_hash_chain(session, ta.id)
    ok_b, bad_b, _ = m.verify_hash_chain(session, tb.id)
    assert ok_a and bad_a is None
    assert ok_b and bad_b is None
    assert session.query(m.AuditEvent).filter(m.AuditEvent.tenant_id == ta.id).count() == 3


class _Coll:
    def __init__(self, name): self.name = name


class _Colls:
    def __init__(self, names): self.collections = [_Coll(n) for n in names]


class _Hit:
    def __init__(self, id, score, payload): self.id, self.score, self.payload = id, score, payload


class _Resp:
    def __init__(self, points): self.points = points


class FakeQdrant:
    """Records the search filter and returns only points matching its tenant_id."""
    def __init__(self, points): self._points, self.captured_filter = points, None

    def get_collections(self):
        from knowledge_service.service import COLLECTION_NAME
        return _Colls([COLLECTION_NAME])

    def query_points(self, *, collection_name, query, query_filter, limit, with_payload):
        self.captured_filter = query_filter
        tenant = next((c.match.value for c in query_filter.must
                       if getattr(c, "key", None) == "tenant_id"), None)
        matched = [p for p in self._points if p.payload.get("tenant_id") == tenant]
        return _Resp(matched[:limit])


class FakeEmbedder:
    vector_size = 4
    def embed(self, text): return [0.0, 0.0, 0.0, 0.0]


def test_qdrant_search_stays_tenant_scoped_with_projects():
    pytest.importorskip("qdrant_client")
    from knowledge_service.service import KnowledgeService
    from knowledge_service.schemas import KnowledgeFilter
    ta, tb = str(uuid.uuid4()), str(uuid.uuid4())
    points = [
        _Hit("p-a", 0.9, {"knowledge_entry_id": "a", "title": "A", "tenant_id": ta}),
        _Hit("p-b", 0.8, {"knowledge_entry_id": "b", "title": "B", "tenant_id": tb}),
    ]
    fake = FakeQdrant(points)
    svc = KnowledgeService(qdrant_client=fake, embedder=FakeEmbedder())
    res = svc.search_similar_incidents("db pool exhausted", KnowledgeFilter(tenant_id=ta))
    assert [r.knowledge_entry_id for r in res] == ["a"]
    tenant_conditions = {getattr(c, "key", None): c.match.value for c in fake.captured_filter.must}
    assert tenant_conditions.get("tenant_id") == ta
