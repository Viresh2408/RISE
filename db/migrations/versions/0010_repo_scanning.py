"""Repository scanning + continuous monitoring (additive DDL).

Adds per-project monitoring columns plus two durable tables:
- repo_scans: scan executions (queued/in_progress/completed/failed)
- repo_findings: normalized deduplicated findings (fingerprint-unique per project)
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0010_repo_scanning"
down_revision = "0009_backfill_project_scope"
branch_labels = None
depends_on = None

NEW_TABLES = ["repo_scans", "repo_findings"]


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
    for col, typ, default in (
        ("monitoring_enabled", sa.Boolean(), "true"),
        ("consecutive_failures", sa.Integer(), "0"),
    ):
        op.add_column("projects", sa.Column(col, typ, nullable=False, server_default=sa.text(default)))
    for col in ("last_commit_sha", "last_scan_status", "last_error"):
        op.add_column("projects",
                      sa.Column(col, sa.String(64) if col == "last_commit_sha" else sa.Text()
                                if col == "last_error" else sa.String(50), nullable=True))
    op.add_column("projects", sa.Column("last_scan_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("projects", sa.Column("next_scan_at", sa.DateTime(timezone=True), nullable=True))

    op.create_table(
        "repo_scans",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True,
                  server_default=sa.text("gen_random_uuid()")),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True),
                  sa.ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False),
        sa.Column("project_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.ForeignKeyConstraint(["tenant_id", "project_id"],
                                ["projects.tenant_id", "projects.id"], ondelete="CASCADE"),
        sa.Column("trigger", sa.String(50), nullable=False, server_default="manual"),
        sa.Column("status", sa.String(50), nullable=False, server_default="queued"),
        sa.Column("branch", sa.String(255), nullable=True),
        sa.Column("commit_sha", sa.String(64), nullable=True),
        sa.Column("findings_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("new_findings_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("stats", postgresql.JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False,
                  server_default=sa.text("now()")),
    )
    op.create_index("idx_repo_scans_project_created", "repo_scans", ["project_id", "created_at"])
    op.create_index("idx_repo_scans_tenant_status", "repo_scans", ["tenant_id", "status"])

    op.create_table(
        "repo_findings",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True,
                  server_default=sa.text("gen_random_uuid()")),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True),
                  sa.ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False),
        sa.Column("project_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.ForeignKeyConstraint(["tenant_id", "project_id"],
                                ["projects.tenant_id", "projects.id"], ondelete="CASCADE"),
        sa.Column("fingerprint", sa.String(64), nullable=False),
        sa.Column("rule_id", sa.String(255), nullable=False),
        sa.Column("category", sa.String(100), nullable=False),
        sa.Column("severity", sa.String(50), nullable=False),
        sa.Column("title", sa.String(500), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("file_path", sa.Text(), nullable=True),
        sa.Column("line_start", sa.Integer(), nullable=True),
        sa.Column("line_end", sa.Integer(), nullable=True),
        sa.Column("evidence", postgresql.JSONB(), nullable=False,
                  server_default=sa.text("'{}'::jsonb")),
        sa.Column("commit_sha", sa.String(64), nullable=True),
        sa.Column("status", sa.String(50), nullable=False, server_default="open"),
        sa.Column("confidence", sa.Float(), nullable=True),
        sa.Column("remediation", sa.Text(), nullable=True),
        sa.Column("incident_id", postgresql.UUID(as_uuid=True),
                  sa.ForeignKey("incidents.id", ondelete="SET NULL"), nullable=True),
        sa.Column("first_seen_at", sa.DateTime(timezone=True), nullable=False,
                  server_default=sa.text("now()")),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False,
                  server_default=sa.text("now()")),
    )
    op.create_unique_constraint("uq_repo_findings_project_fingerprint", "repo_findings",
                                ["tenant_id", "project_id", "fingerprint"])
    op.create_index("idx_repo_findings_project_status", "repo_findings", ["project_id", "status"])
    op.create_index("idx_repo_findings_incident", "repo_findings", ["incident_id"])

    try:
        _apply_rls_and_grants(NEW_TABLES)
    except Exception:
        pass


def downgrade() -> None:
    try:
        _drop_rls(NEW_TABLES)
    except Exception:
        pass
    op.drop_table("repo_findings")
    op.drop_table("repo_scans")
    for col in ("next_scan_at", "last_scan_at", "last_error", "last_scan_status",
                "last_commit_sha", "consecutive_failures", "monitoring_enabled"):
        op.drop_column("projects", col)
