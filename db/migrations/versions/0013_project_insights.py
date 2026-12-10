"""Cached LLM insight narratives per project.

One row per (tenant_id, project_id). ``input_hash`` fingerprints the grounded
telemetry snapshot the narrative was generated from, so a stale row is
detectable without trusting the prose itself.
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0013_project_insights"
down_revision = "0012_user_slack_identity"
branch_labels = None
depends_on = None

TABLE = "project_insights"


def upgrade() -> None:
    op.create_table(
        TABLE,
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column(
            "tenant_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("tenants.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("project_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["tenant_id", "project_id"],
            ["projects.tenant_id", "projects.id"],
            ondelete="CASCADE",
        ),
        sa.Column("input_hash", sa.String(64), nullable=False),
        sa.Column("narrative", sa.Text(), nullable=False),
        sa.Column(
            "observations",
            postgresql.JSONB(),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column(
            "generated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.UniqueConstraint(
            "tenant_id", "project_id", name="uq_project_insights_tenant_project"
        ),
    )
    try:
        op.execute(f"ALTER TABLE {TABLE} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {TABLE} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY tenant_isolation_policy ON {TABLE} "
            f"FOR ALL USING (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid)"
        )
        op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON {TABLE} TO rise_app")
    except Exception:
        pass


def downgrade() -> None:
    try:
        op.execute(f"DROP POLICY IF EXISTS tenant_isolation_policy ON {TABLE}")
        op.execute(f"ALTER TABLE {TABLE} DISABLE ROW LEVEL SECURITY")
    except Exception:
        pass
    op.drop_table(TABLE)
