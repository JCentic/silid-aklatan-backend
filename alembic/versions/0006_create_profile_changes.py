"""Create the profile_changes table.

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-08

It keeps one row for each role change and student ID fix made by staff.
RLS is on with no policies, so Supabase's public API cannot read the table.
"""
from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0006"
down_revision: str | Sequence[str] | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "profile_changes",
        sa.Column("id", sa.Integer(), sa.Identity(), nullable=False),
        sa.Column("profile_id", sa.Uuid(), nullable=False),
        sa.Column("changed_by", sa.Uuid(), nullable=False),
        sa.Column("field", sa.Text(), nullable=False),
        sa.Column("old_value", sa.Text(), nullable=True),
        sa.Column("new_value", sa.Text(), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column(
            "changed_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.PrimaryKeyConstraint("id", name="pk_profile_changes"),
        # No cascade: an account with logged changes cannot be deleted.
        sa.ForeignKeyConstraint(
            ["profile_id"], ["profiles.id"], name="fk_profile_changes_profile_id"
        ),
        sa.ForeignKeyConstraint(
            ["changed_by"], ["profiles.id"], name="fk_profile_changes_changed_by"
        ),
        sa.CheckConstraint("field IN ('role', 'student_id')", name="ck_profile_changes_field"),
    )
    op.create_index("ix_profile_changes_changed_at", "profile_changes", ["changed_at"])
    op.execute("ALTER TABLE profile_changes ENABLE ROW LEVEL SECURITY")


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index("ix_profile_changes_changed_at", table_name="profile_changes")
    op.drop_table("profile_changes")
