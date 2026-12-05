"""Create the chat_usage and chat_daily_totals tables.

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-05

RLS is on with no policies, so Supabase's public API cannot read the tables.
"""
from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0005"
down_revision: str | Sequence[str] | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "chat_usage",
        sa.Column("profile_id", sa.Uuid(), nullable=False),
        sa.Column("day", sa.Date(), nullable=False),
        sa.Column("count", sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint("profile_id", "day", name="pk_chat_usage"),
        sa.ForeignKeyConstraint(["profile_id"], ["profiles.id"], name="fk_chat_usage_profile_id"),
        sa.CheckConstraint("count >= 0", name="ck_chat_usage_count"),
    )
    op.execute("ALTER TABLE chat_usage ENABLE ROW LEVEL SECURITY")
    op.create_table(
        "chat_daily_totals",
        sa.Column("day", sa.Date(), nullable=False),
        sa.Column("count", sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint("day", name="pk_chat_daily_totals"),
        sa.CheckConstraint("count >= 0", name="ck_chat_daily_totals_count"),
    )
    op.execute("ALTER TABLE chat_daily_totals ENABLE ROW LEVEL SECURITY")


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_table("chat_daily_totals")
    op.drop_table("chat_usage")
