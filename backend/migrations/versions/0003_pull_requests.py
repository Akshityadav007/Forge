"""Add pull requests, discussions, and review history."""
from alembic import op
import sqlalchemy as sa

revision = "0003_pull_requests"
down_revision = "0002_personal_access_tokens"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table("pull_requests",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("repository_id", sa.Integer(), sa.ForeignKey("repositories.id", ondelete="CASCADE"), nullable=False),
        sa.Column("number", sa.Integer(), nullable=False),
        sa.Column("author_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("source_branch", sa.String(length=255), nullable=False),
        sa.Column("target_branch", sa.String(length=255), nullable=False),
        sa.Column("state", sa.String(length=16), nullable=False),
        sa.Column("merge_commit_oid", sa.String(length=40), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("merged_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("repository_id", "number", name="uq_pull_number_per_repo"),
    )
    op.create_index("ix_pull_requests_repository_id", "pull_requests", ["repository_id"])
    op.create_index("ix_pull_requests_author_id", "pull_requests", ["author_id"])
    op.create_index("ix_pull_requests_state", "pull_requests", ["state"])
    op.create_table("pull_request_comments",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("pull_request_id", sa.Integer(), sa.ForeignKey("pull_requests.id", ondelete="CASCADE"), nullable=False),
        sa.Column("author_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_pull_request_comments_pull_request_id", "pull_request_comments", ["pull_request_id"])
    op.create_index("ix_pull_request_comments_author_id", "pull_request_comments", ["author_id"])
    op.create_table("pull_request_reviews",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("pull_request_id", sa.Integer(), sa.ForeignKey("pull_requests.id", ondelete="CASCADE"), nullable=False),
        sa.Column("reviewer_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("commit_oid", sa.String(length=40), nullable=False),
        sa.Column("state", sa.String(length=24), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_pull_request_reviews_pull_request_id", "pull_request_reviews", ["pull_request_id"])
    op.create_index("ix_pull_request_reviews_reviewer_id", "pull_request_reviews", ["reviewer_id"])


def downgrade():
    op.drop_table("pull_request_reviews")
    op.drop_table("pull_request_comments")
    op.drop_table("pull_requests")
