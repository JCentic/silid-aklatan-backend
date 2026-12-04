"""Create the books table.

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-04

RLS is on with no policies, so Supabase's public API cannot read the table.
"""
from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0003"
down_revision: str | Sequence[str] | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "books",
        sa.Column("id", sa.Integer(), sa.Identity(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("author", sa.Text(), nullable=False),
        sa.Column("subject", sa.Text(), nullable=False),
        sa.Column("copies_total", sa.Integer(), server_default=sa.text("5"), nullable=False),
        sa.Column("is_retired", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("ol_work_key", sa.Text(), nullable=True),
        sa.Column("cover_id", sa.Integer(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.PrimaryKeyConstraint("id", name="pk_books"),
        sa.UniqueConstraint("ol_work_key", name="uq_books_ol_work_key"),
        sa.CheckConstraint("copies_total > 0", name="ck_books_copies_total"),
    )
    op.create_index(
        "uq_books_title_author",
        "books",
        [sa.text("lower(title)"), sa.text("lower(author)")],
        unique=True,
    )
    op.execute("ALTER TABLE books ENABLE ROW LEVEL SECURITY")


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_table("books")
