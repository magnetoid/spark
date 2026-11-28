"""Evergreen posts: an end date, and a new angle written by the AI each time

Revision ID: e85f9012a345
Revises: d74e8f901234
Create Date: 2026-11-18
"""

import sqlalchemy as sa

from alembic import op

revision = "e85f9012a345"
down_revision = "d74e8f901234"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("posts") as b:
        b.add_column(sa.Column("evergreen_until", sa.Date(), nullable=True))
        b.add_column(sa.Column("evergreen_last_at", sa.DateTime(timezone=True), nullable=True))
        b.add_column(
            sa.Column(
                "evergreen_rewrite", sa.Boolean(), nullable=False, server_default=sa.false()
            )
        )


def downgrade() -> None:
    with op.batch_alter_table("posts") as b:
        b.drop_column("evergreen_rewrite")
        b.drop_column("evergreen_last_at")
        b.drop_column("evergreen_until")
