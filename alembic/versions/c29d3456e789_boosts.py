"""Boosts: paid promotion of published posts, approved by an owner

Revision ID: c29d3456e789
Revises: b18c2345d678
Create Date: 2026-12-04
"""

import sqlalchemy as sa

from alembic import op

revision = "c29d3456e789"
down_revision = "b18c2345d678"
branch_labels = None
depends_on = None


def upgrade() -> None:
    def user(name: str) -> sa.Column:
        return sa.Column(
            name, sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True
        )

    op.create_table(
        "boosts",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "brand_id",
            sa.Integer(),
            sa.ForeignKey("brands.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
        sa.Column(
            "target_id",
            sa.Integer(),
            sa.ForeignKey("post_targets.id", ondelete="SET NULL"),
            nullable=True,
            index=True,
        ),
        sa.Column(
            "account_id",
            sa.Integer(),
            sa.ForeignKey("social_accounts.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("ad_account_id", sa.String(64), nullable=True),
        sa.Column("amount", sa.Integer(), nullable=False),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("days", sa.Integer(), nullable=False),
        sa.Column("goal", sa.String(24), nullable=False, server_default="engagement"),
        sa.Column("countries", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default="requested", index=True),
        user("requested_by_id"),
        user("approved_by_id"),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("remote_id", sa.String(64), nullable=True),
        sa.Column("error", sa.String(500), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("ends_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("spend", sa.Float(), nullable=True),
        sa.Column("impressions", sa.Integer(), nullable=True),
        sa.Column("reach", sa.Integer(), nullable=True),
        sa.Column("clicks", sa.Integer(), nullable=True),
        sa.Column("synced_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    )


def downgrade() -> None:
    op.drop_table("boosts")
