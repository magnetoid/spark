"""Contacts: the post a lead came from and how it came in

Revision ID: a07b1234c567
Revises: f96a0123b456
Create Date: 2026-11-30
"""

import sqlalchemy as sa

from alembic import op

revision = "a07b1234c567"
down_revision = "f96a0123b456"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("contacts") as b:
        b.add_column(sa.Column("source_target_id", sa.Integer(), nullable=True))
        b.add_column(sa.Column("source_kind", sa.String(16), nullable=True))
        b.create_foreign_key(
            "fk_contacts_source_target_id",
            "post_targets",
            ["source_target_id"],
            ["id"],
            ondelete="SET NULL",
        )
        b.create_index("ix_contacts_source_target_id", ["source_target_id"])


def downgrade() -> None:
    with op.batch_alter_table("contacts") as b:
        b.drop_index("ix_contacts_source_target_id")
        b.drop_constraint("fk_contacts_source_target_id", type_="foreignkey")
        b.drop_column("source_kind")
        b.drop_column("source_target_id")
