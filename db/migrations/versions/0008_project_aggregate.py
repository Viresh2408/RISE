"""Project aggregate + monitoring-domain tables (additive DDL)."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0008_project_aggregate"
down_revision = "0007_approval_intent"
branch_labels = None
depends_on = None

# Every new tenant-scoped table. The GRANT in 0001 ("ON ALL TABLES") is NOT
# retroactive, so each new table needs its own ENABLE/FORCE RLS + policy + GRANT.
# Tasks 2-4 append their table names here.
NEW_TABLES = [
    "projects",
]


def _apply_rls_and_grants(table_names: list[str]) -> None:
    for tbl in table_names:
        op.execute(f"ALTER TABLE {tbl} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {tbl} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY tenant_isolation_policy ON {tbl} "
            f"FOR ALL USING (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid)"
        )
        op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON {tbl} TO rise_app")


def _drop_rls(table_names: list[str]) -> None:
    for tbl in table_names:
        op.execute(f"DROP POLICY IF EXISTS tenant_isolation_policy ON {tbl}")
        op.execute(f"ALTER TABLE {tbl} DISABLE ROW LEVEL SECURITY")


def upgrade() -> None:
    op.create_table(
        "projects",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("tags", postgresql.JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("environment", sa.String(100), nullable=False),
        sa.Column("repo_url", sa.Text(), nullable=True),
        sa.Column("default_branch", sa.String(255), nullable=True),
        sa.Column("deploy_config", postgresql.JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("runtime_config", postgresql.JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("health_config", postgresql.JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("status", sa.String(50), nullable=False, server_default="onboarding"),
        sa.Column("created_by", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    )
    op.create_index("idx_projects_tenant_status", "projects", ["tenant_id", "status"])

    # --- Task 2/3/4 insert their op.create_table(...) calls here ---

    _apply_rls_and_grants(NEW_TABLES)

    # project_id on existing scoped tables (nullable; backfilled in 0009).
    for tbl in ("services", "incidents", "remediation_actions"):
        op.add_column(tbl, sa.Column("project_id", postgresql.UUID(as_uuid=True),
                                     sa.ForeignKey("projects.id", ondelete="SET NULL"), nullable=True))
        op.create_index(f"idx_{tbl}_project_id", tbl, ["project_id"])


def downgrade() -> None:
    for tbl in ("remediation_actions", "incidents", "services"):
        op.drop_index(f"idx_{tbl}_project_id", table_name=tbl)
        op.drop_column(tbl, "project_id")

    _drop_rls(NEW_TABLES)
    # --- Task 2/3/4 insert their op.drop_table(...) calls here (reverse order) ---
    op.drop_index("idx_projects_tenant_status", table_name="projects")
    op.drop_table("projects")
