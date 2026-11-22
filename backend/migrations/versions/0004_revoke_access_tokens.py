"""Add per-user access token version for immediate revocation."""
from alembic import op
import sqlalchemy as sa

revision = "0004_revoke_access_tokens"
down_revision = "0003_pull_requests"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "users",
        sa.Column("auth_version", sa.Integer(), nullable=False, server_default="0"),
    )


def downgrade():
    op.drop_column("users", "auth_version")
