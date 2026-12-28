"""Verification lifecycle columns for measurement-gated resolution.

Extends ``verification_results`` (table + RLS exist since migration 0001) with
the durable state the post-settle re-verification lifecycle needs:

- lifecycle_state: pending | resolved | failed | exhausted (NULL = ad-hoc
  verification without an approval lifecycle)
- fix_completed_at / commit_sha: the fix anchor the verification is attached to
- settle_deadline: fix_completed_at + settle window; re-checks never run earlier
- attempts: bounded retry counter for the drain loop (1 = initial verification)
- idx_verification_results_lifecycle: drain scan index
"""

from alembic import op
import sqlalchemy as sa

revision = "0011_verification_lifecycle"
down_revision = "0010_repo_scanning"
branch_labels = None
depends_on = None

NEW_COLUMNS = (
    ("lifecycle_state", sa.String(50), True, None),
    ("fix_completed_at", sa.DateTime(timezone=True), True, None),
    ("commit_sha", sa.String(64), True, None),
    ("settle_deadline", sa.DateTime(timezone=True), True, None),
    ("attempts", sa.Integer(), False, sa.text("'1'")),
)


def upgrade() -> None:
    for name, col_type, nullable, default in NEW_COLUMNS:
        op.add_column(
            "verification_results",
            sa.Column(
                name,
                col_type,
                nullable=nullable,
                server_default=default if default is not None else None,
            ),
        )
    op.create_index(
        "idx_verification_results_lifecycle",
        "verification_results",
        ["lifecycle_state", "checked_at"],
    )


def downgrade() -> None:
    op.drop_index(
        "idx_verification_results_lifecycle", table_name="verification_results"
    )
    for name, _type, _nullable, _default in reversed(NEW_COLUMNS):
        op.drop_column("verification_results", name)
