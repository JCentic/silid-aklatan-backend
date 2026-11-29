"""Turn on RLS for the alembic_version table.

Revision ID: 0001
Revises:
Create Date: 2026-11-29

Alembic makes this table in the public schema, which Supabase's public API can
reach. RLS with no policies blocks that. The table owner, which runs the
migrations, is not blocked.
"""
from collections.abc import Sequence

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0001"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.execute("ALTER TABLE alembic_version ENABLE ROW LEVEL SECURITY")


def downgrade() -> None:
    """Downgrade schema."""
    op.execute("ALTER TABLE alembic_version DISABLE ROW LEVEL SECURITY")
