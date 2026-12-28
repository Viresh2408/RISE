"""Composite-FK integrity: project_id must reference a project IN THE SAME tenant.

WS-0 Task 7 (post-review hardening). Each project-scoped table carries both a
``tenant_id`` and a ``project_id``. A plain single-column ``project_id -> projects.id``
FK would happily accept a project owned by a DIFFERENT tenant. The real guard is a
TABLE-LEVEL composite FK ``(tenant_id, project_id) -> projects(tenant_id, id)``,
whose target is the ``UNIQUE (tenant_id, id)`` constraint on ``projects``.

These are STRUCTURAL assertions over the SQLAlchemy metadata (introspecting
``Table.foreign_key_constraints``), so they run on the default SQLite unit path
with no live Postgres. The BEHAVIOURAL proof that Postgres actually rejects a
cross-tenant row lives in ``tests/test_project_tenant_fk_integrity.py`` (the
integration gate), because SQLite does not enforce FKs by default.
"""

import pytest
from sqlalchemy import UniqueConstraint, create_engine

from db.base import Base
import db.models as m

# project_id NOT NULL -> cascade with the parent project.
NEW_SCOPED = [
    "Deployment", "ComputeResource", "KubernetesResource", "HealthSnapshot",
    "AlertRule", "Alert", "NotificationRule", "SecurityFinding", "Secret",
]
# project_id NULLABLE legacy tables -> SET NULL (MATCH SIMPLE skips the check
# when project_id IS NULL, so backfilled/null rows are unaffected).
LEGACY_SCOPED = ["Service", "Incident", "RemediationAction"]


def _composite_project_fk(table):
    """Return (constraint, {local_col: (referred_table, referred_col)}) for the
    FK whose constrained columns are exactly {tenant_id, project_id}, else (None, None)."""
    for fk in table.foreign_key_constraints:
        local = {c.name for c in fk.columns}
        if local == {"tenant_id", "project_id"}:
            pairs = {el.parent.name: (el.column.table.name, el.column.name) for el in fk.elements}
            return fk, pairs
    return None, None


@pytest.mark.parametrize("model_name", NEW_SCOPED + LEGACY_SCOPED)
def test_scoped_table_has_composite_project_fk(model_name):
    table = getattr(m, model_name).__table__
    fk, pairs = _composite_project_fk(table)
    assert fk is not None, f"{model_name} missing composite (tenant_id, project_id) FK"
    assert pairs == {
        "tenant_id": ("projects", "tenant_id"),
        "project_id": ("projects", "id"),
    }, f"{model_name} composite FK points at the wrong target: {pairs}"


@pytest.mark.parametrize("model_name", NEW_SCOPED)
def test_new_table_composite_fk_cascades(model_name):
    fk, _ = _composite_project_fk(getattr(m, model_name).__table__)
    assert fk.ondelete == "CASCADE", f"{model_name} composite FK must ON DELETE CASCADE"


@pytest.mark.parametrize("model_name", LEGACY_SCOPED)
def test_legacy_table_composite_fk_set_null(model_name):
    fk, _ = _composite_project_fk(getattr(m, model_name).__table__)
    assert fk.ondelete == "SET NULL", f"{model_name} composite FK must ON DELETE SET NULL"


def test_project_id_has_no_standalone_fk():
    """The single-column project_id -> projects.id FK must be GONE: it is replaced
    by the composite constraint. A lingering single-col FK would re-admit the
    cross-tenant hole the composite FK closes."""
    for model_name in NEW_SCOPED + LEGACY_SCOPED:
        table = getattr(m, model_name).__table__
        for fk in table.foreign_key_constraints:
            local = {c.name for c in fk.columns}
            assert local != {"project_id"}, (
                f"{model_name} still has a standalone project_id FK; "
                "it must be folded into the composite (tenant_id, project_id) FK"
            )


def test_projects_has_tenant_id_unique_constraint():
    uniques = [c for c in m.Project.__table__.constraints if isinstance(c, UniqueConstraint)]
    assert any({col.name for col in u.columns} == {"tenant_id", "id"} for u in uniques), (
        "projects needs UNIQUE (tenant_id, id) to serve as the composite-FK target"
    )


def test_models_create_all_cleanly_on_sqlite():
    """The composite FKs + the new UNIQUE must still compile and build via
    create_all on the SQLite unit path (FK enforcement off there is fine)."""
    engine = create_engine("sqlite:///:memory:")
    try:
        Base.metadata.create_all(bind=engine)
    finally:
        engine.dispose()
