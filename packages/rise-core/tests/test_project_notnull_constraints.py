"""NOT NULL enforcement for project-scoped tables (SQLite unit path).

Deferred Task 6 add-in. The new project-aggregate tables declare both
``tenant_id`` and ``project_id`` as NOT NULL. SQLite enforces NOT NULL
*regardless* of the ``foreign_keys`` pragma (that pragma governs FK resolution,
not column nullability), so these negative tests fire on the default unit path
with no live Postgres and no FK enforcement.

Sample justification (representative, not exhaustive over all 12 new tables):
  * ``ComputeResource`` — resource-inventory cluster; also exercises the renamed
    ``metadata`` DB column (the same mapping used by ``KubernetesResource``).
  * ``Alert``           — alerting cluster; carries an EXTRA mandatory FK
    (``rule_id``) beyond tenant/project, proving the tenant/project NOT NULLs are
    independent of other required FKs.
  * ``Secret``          — settings/security cluster; a reference-only row guarded
    by a composite unique index.
  * ``HealthSnapshot``  — monitoring cluster; has an OPTIONAL sibling FK
    (``service_id``), so this pins that ``tenant_id``/``project_id`` stay
    mandatory even when a neighbouring FK is nullable.

These four span the four functional clusters of the new tables and the structural
variations (renamed column, extra mandatory FK, composite unique index, nullable
sibling FK). Every remaining new table that has a ``project_id``
(``Deployment``, ``KubernetesResource``, ``AlertRule``, ``NotificationRule``,
``SecurityFinding``) uses the identical ``nullable=False`` ``mapped_column`` idiom
for ``tenant_id``/``project_id``, so the sample is behaviourally exhaustive for the
constraint under test. (``Team``/``Project`` are tenant-scoped only — no
``project_id`` — so they are out of scope for the project_id half.)
"""

import uuid

import pytest
from sqlalchemy import create_engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from db.base import Base
import db.models as m

_SAMPLE = ["ComputeResource", "Alert", "Secret", "HealthSnapshot"]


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


def _complete_kwargs(model_name):
    """Kwargs that satisfy EVERY NOT NULL column of the model (random FK uuids are
    fine — the SQLite unit path does not enforce FKs, only nullability)."""
    kwargs = {"tenant_id": uuid.uuid4(), "project_id": uuid.uuid4()}
    if model_name == "ComputeResource":
        kwargs.update(kind="container", name="api-pod", status="running")
    elif model_name == "Alert":
        kwargs.update(rule_id=uuid.uuid4(), state="firing")
    elif model_name == "Secret":
        kwargs.update(key="DB_PASSWORD", provider="aws_secrets_manager",
                      reference="arn:aws:secretsmanager:us-east-1:0:secret:db")
    elif model_name == "HealthSnapshot":
        kwargs.update(status="degraded")
    else:  # pragma: no cover - guard against an unlisted sample entry
        raise AssertionError(f"no kwargs factory for {model_name}")
    return kwargs


@pytest.mark.parametrize("model_name", _SAMPLE)
def test_complete_row_inserts_on_unit_path(session: Session, model_name):
    """Positive control: the SAME kwargs WITH tenant_id+project_id insert cleanly,
    so the negative tests below fail solely because of the dropped NOT NULL column."""
    session.add(getattr(m, model_name)(**_complete_kwargs(model_name)))
    session.flush()  # must NOT raise


@pytest.mark.parametrize("model_name", _SAMPLE)
def test_missing_project_id_raises_integrity_error(session: Session, model_name):
    kwargs = _complete_kwargs(model_name)
    kwargs.pop("project_id")
    session.add(getattr(m, model_name)(**kwargs))
    with pytest.raises(IntegrityError):
        session.flush()
    session.rollback()


@pytest.mark.parametrize("model_name", _SAMPLE)
def test_missing_tenant_id_raises_integrity_error(session: Session, model_name):
    kwargs = _complete_kwargs(model_name)
    kwargs.pop("tenant_id")
    session.add(getattr(m, model_name)(**kwargs))
    with pytest.raises(IntegrityError):
        session.flush()
    session.rollback()
