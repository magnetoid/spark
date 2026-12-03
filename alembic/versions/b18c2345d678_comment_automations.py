"""Comment-to-message replies: automations and what each one sent

Revision ID: b18c2345d678
Revises: a07b1234c567
Create Date: 2026-12-02
"""

import sqlalchemy as sa

from alembic import op

revision = "b18c2345d678"
down_revision = "a07b1234c567"
branch_labels = None
depends_on = None


def _stamps() -> list[sa.Column]:
    return [
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    ]


def upgrade() -> None:
    op.create_table(
        "comment_automations",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "brand_id",
            sa.Integer(),
            sa.ForeignKey("brands.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
        sa.Column(
            "account_id",
            sa.Integer(),
            sa.ForeignKey("social_accounts.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("keywords", sa.JSON(), nullable=False),
        sa.Column("match_mode", sa.String(16), nullable=False, server_default="word"),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("active_since", sa.DateTime(timezone=True), nullable=True),
        sa.Column("paused_reason", sa.String(24), nullable=True),
        sa.Column(
            "created_by_id",
            sa.Integer(),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        *_stamps(),
    )
    op.create_table(
        "automation_sends",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "brand_id",
            sa.Integer(),
            sa.ForeignKey("brands.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
        sa.Column(
            "account_id",
            sa.Integer(),
            sa.ForeignKey("social_accounts.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
        sa.Column(
            "automation_id",
            sa.Integer(),
            sa.ForeignKey("comment_automations.id", ondelete="SET NULL"),
            nullable=True,
            index=True,
        ),
        sa.Column(
            "inbox_item_id",
            sa.Integer(),
            sa.ForeignKey("inbox_items.id", ondelete="CASCADE"),
            nullable=False,
            unique=True,
        ),
        sa.Column("person", sa.String(255), nullable=False, index=True),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("reason", sa.String(300), nullable=True),
        sa.Column("message", sa.Text(), nullable=False, server_default=""),
        sa.Column("remote_id", sa.String(255), nullable=True),
        *_stamps(),
    )


def downgrade() -> None:
    op.drop_table("automation_sends")
    op.drop_table("comment_automations")
