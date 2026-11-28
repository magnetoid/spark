"""Inbox: when the post under a comment went out, so fresh posts can come first

Revision ID: f96a0123b456
Revises: e85f9012a345
Create Date: 2026-11-28
"""

import sqlalchemy as sa

from alembic import op

revision = "f96a0123b456"
down_revision = "e85f9012a345"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("inbox_items") as b:
        b.add_column(sa.Column("post_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("inbox_items") as b:
        b.drop_column("post_at")
