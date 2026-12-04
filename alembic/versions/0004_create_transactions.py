"""Create the transactions table.

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-04

RLS is on with no policies, so Supabase's public API cannot read the table.
"""
from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0004"
down_revision: str | Sequence[str] | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

HOLDING = "status IN ('Requested', 'Ready for pickup', 'Borrowed')"


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "transactions",
        sa.Column("id", sa.Integer(), sa.Identity(), nullable=False),
        sa.Column("profile_id", sa.Uuid(), nullable=False),
        sa.Column("book_id", sa.Integer(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("requested_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("ready_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("borrowed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("due_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("returned_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.PrimaryKeyConstraint("id", name="pk_transactions"),
        # No cascade: a student or book with records cannot be deleted.
        sa.ForeignKeyConstraint(["profile_id"], ["profiles.id"], name="fk_transactions_profile_id"),
        sa.ForeignKeyConstraint(["book_id"], ["books.id"], name="fk_transactions_book_id"),
        sa.CheckConstraint(
            "status IN ('Requested', 'Ready for pickup', 'Borrowed', 'Returned', "
            "'Cancelled', 'Rejected', 'Expired', 'Voided')",
            name="ck_transactions_status",
        ),
    )
    op.create_index(
        "uq_transactions_holding",
        "transactions",
        ["profile_id", "book_id"],
        unique=True,
        postgresql_where=sa.text(HOLDING),
    )
    op.create_index(
        "ix_transactions_book_holding",
        "transactions",
        ["book_id"],
        postgresql_where=sa.text(HOLDING),
    )
    op.create_index(
        "ix_transactions_profile_created", "transactions", ["profile_id", "created_at"]
    )
    op.execute("ALTER TABLE transactions ENABLE ROW LEVEL SECURITY")


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_table("transactions")
