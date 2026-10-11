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


def test_secret_stores_reference_only_never_a_value(session: Session):
    # Guard the honesty invariant: no column may hold a secret value or ciphertext.
    cols = set(m.Secret.__table__.columns.keys())
    forbidden = {"value", "secret_value", "ciphertext", "cipher_text", "plaintext", "secret"}
    assert cols.isdisjoint(forbidden), f"Secret must store references only; found {cols & forbidden}"
    assert {"key", "provider", "reference"}.issubset(cols)


def test_secret_reference_roundtrip(session: Session):
    tenant = m.Tenant(name="Acme")
    session.add(tenant)
    session.flush()
    proj = m.Project(tenant_id=tenant.id, name="checkout", environment="production", status="monitoring")
    session.add(proj)
    session.flush()
    sec = m.Secret(
        tenant_id=tenant.id, project_id=proj.id, key="DATABASE_URL",
        provider="aws_secrets_manager", reference="arn:aws:secretsmanager:us-east-1:1:secret:db",
    )
    session.add(sec)
    session.flush()
    got = session.get(m.Secret, sec.id)
    assert got.reference.startswith("arn:aws:secretsmanager")
    assert got.provider == "aws_secrets_manager"


def test_team_and_membership_roundtrip(session: Session):
    tenant = m.Tenant(name="Acme")
    session.add(tenant)
    session.flush()
    user = m.User(tenant_id=tenant.id, email="alice@acme.com", role="admin")
    session.add(user)
    session.flush()
    team = m.Team(tenant_id=tenant.id, name="Platform")
    session.add(team)
    session.flush()
    member = m.Membership(tenant_id=tenant.id, team_id=team.id, user_id=user.id, role="owner")
    session.add(member)
    session.flush()
    got = session.get(m.Membership, member.id)
    assert got.role == "owner"
    assert got.team_id == team.id
    # Team is tenant-scoped, NOT project-scoped.
    assert "project_id" not in m.Team.__table__.columns
    assert "project_id" not in m.Membership.__table__.columns


def test_member_role_dto_literal():
    from schemas.monitoring import MembershipDTO
    dto = MembershipDTO(id=str(uuid.uuid4()), team_id=str(uuid.uuid4()),
                        user_id=str(uuid.uuid4()), role="developer")
    assert dto.role == "developer"
    with pytest.raises(ValueError):
        MembershipDTO(id="x", team_id="y", user_id="z", role="superadmin")
