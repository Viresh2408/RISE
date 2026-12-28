"""Backfill: one explicit 'Legacy' project per tenant; repoint existing rows.

This is an EXPLICIT, visible backfill (a real 'Legacy' project row), never a
silent reinterpretation of old rows. Runs as the migration superuser, which
bypasses RLS, so it can see and repoint every tenant's rows.

The data operations are dialect-aware. On PostgreSQL (prod / integration) the
upgrade uses server-side gen_random_uuid()/jsonb/now(), matching 0008's column
defaults. On SQLite (the unit fallback path, see packages/rise-core/db/session.py)
it uses a Python-generated UUID and portable literals so the backfill can be
exercised without a live Postgres. The downgrade uses a portable expanding IN,
so it round-trips on both dialects. Logic lives in bind-taking helpers so the
unit suite can drive it directly without an Alembic migration context.

Downgrade is non-destructive and tenant-safe: each backfilled project is stamped
with a durable, machine-checkable sentinel in ``description`` (_BACKFILL_MARKER),
and downgrade reverses ONLY projects carrying that sentinel. A user's own project
that merely happens to be named "Legacy" never carries the sentinel and is left
completely untouched. Plain string equality on ``description`` keeps the match
portable across SQLite and Postgres (no JSON-extraction).
"""

import uuid

from alembic import op
import sqlalchemy as sa

revision = "0009_backfill_project_scope"
down_revision = "0008_project_aggregate"
branch_labels = None
depends_on = None

LEGACY_PROJECT_NAME = "Legacy"
# Durable sentinel stamped on every backfilled project so downgrade can reverse
# ONLY these rows — never a real project that happens to be named "Legacy".
_BACKFILL_MARKER = "RISE auto-created backfill (migration 0009)"
_SCOPED_TABLES = ("services", "incidents", "remediation_actions")


def _backfill_upgrade(bind) -> None:
    tenants = bind.execute(sa.text("SELECT id FROM tenants")).fetchall()
    for (tenant_id,) in tenants:
        if bind.dialect.name == "postgresql":
            project_id = bind.execute(
                sa.text(
                    "INSERT INTO projects "
                    "(id, tenant_id, name, description, environment, status, tags, "
                    " deploy_config, runtime_config, health_config, created_at) "
                    "VALUES (gen_random_uuid(), :tid, :name, :desc, 'production', "
                    " 'monitoring', '[]'::jsonb, '{}'::jsonb, '{}'::jsonb, '{}'::jsonb, now()) "
                    "RETURNING id"
                ),
                {"tid": tenant_id, "name": LEGACY_PROJECT_NAME, "desc": _BACKFILL_MARKER},
            ).scalar_one()
        else:
            project_id = str(uuid.uuid4())
            bind.execute(
                sa.text(
                    "INSERT INTO projects "
                    "(id, tenant_id, name, description, environment, status, tags, "
                    " deploy_config, runtime_config, health_config, created_at) "
                    "VALUES (:pid, :tid, :name, :desc, 'production', 'monitoring', "
                    " '[]', '{}', '{}', '{}', CURRENT_TIMESTAMP)"
                ),
                {"pid": project_id, "tid": tenant_id, "name": LEGACY_PROJECT_NAME,
                 "desc": _BACKFILL_MARKER},
            )
        for tbl in _SCOPED_TABLES:
            bind.execute(
                sa.text(f"UPDATE {tbl} SET project_id = :pid "  # nosemgrep: python.sqlalchemy.security.audit.avoid-sqlalchemy-text.avoid-sqlalchemy-text
                        f"WHERE tenant_id = :tid AND project_id IS NULL"),
                {"pid": project_id, "tid": tenant_id},
            )


def _backfill_downgrade(bind) -> None:
    rows = bind.execute(
        sa.text("SELECT id FROM projects WHERE description = :marker"),
        {"marker": _BACKFILL_MARKER},
    ).fetchall()
    legacy_ids = [r[0] for r in rows]
    if legacy_ids:
        for tbl in _SCOPED_TABLES:
            bind.execute(
                sa.text(f"UPDATE {tbl} SET project_id = NULL WHERE project_id IN :ids")  # nosemgrep: python.sqlalchemy.security.audit.avoid-sqlalchemy-text.avoid-sqlalchemy-text
                .bindparams(sa.bindparam("ids", expanding=True)),
                {"ids": legacy_ids},
            )
        bind.execute(
            sa.text("DELETE FROM projects WHERE description = :marker"),
            {"marker": _BACKFILL_MARKER},
        )


def upgrade() -> None:
    _backfill_upgrade(op.get_bind())


def downgrade() -> None:
    _backfill_downgrade(op.get_bind())
