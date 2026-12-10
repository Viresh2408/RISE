"""Slack identity binding on users.

Adds nullable ``slack_team_id`` / ``slack_user_id`` columns so a Slack actor
clicking a ChatOps approval button can be mapped to the persisted RISE user and
delegated to the same anchored Approval path as the UI (ADR-005).

A unique index on ``(slack_team_id, slack_user_id)`` prevents one Slack identity
from being bound to multiple RISE actors. Both columns are nullable, so existing
users and unbound users are unaffected.
"""

from alembic import op
import sqlalchemy as sa

revision = "0012_user_slack_identity"
down_revision = "0011_verification_lifecycle"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "users", sa.Column("slack_team_id", sa.String(255), nullable=True)
    )
    op.add_column(
        "users", sa.Column("slack_user_id", sa.String(255), nullable=True)
    )
    op.create_index(
        "uq_users_slack_identity",
        "users",
        ["slack_team_id", "slack_user_id"],
        unique=True,
    )


def downgrade() -> None:
    op.drop_index("uq_users_slack_identity", table_name="users")
    op.drop_column("users", "slack_user_id")
    op.drop_column("users", "slack_team_id")
