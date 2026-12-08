import uuid
from datetime import datetime
from enum import StrEnum

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Identity, Index, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class ChangedField(StrEnum):
    ROLE = "role"
    STUDENT_ID = "student_id"


class ProfileChange(Base):
    """One role change or student ID fix by staff. Rows are never edited or deleted."""

    __tablename__ = "profile_changes"
    __table_args__ = (
        CheckConstraint("field IN ('role', 'student_id')", name="ck_profile_changes_field"),
        # For the change log, newest first.
        Index("ix_profile_changes_changed_at", "changed_at"),
    )

    id: Mapped[int] = mapped_column(Identity(), primary_key=True)
    # The account that was changed.
    profile_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("profiles.id", name="fk_profile_changes_profile_id")
    )
    # The staff member who made the change.
    changed_by: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("profiles.id", name="fk_profile_changes_changed_by")
    )
    field: Mapped[str] = mapped_column(Text)
    old_value: Mapped[str | None] = mapped_column(Text)  # Empty when no student ID was saved yet.
    new_value: Mapped[str] = mapped_column(Text)
    reason: Mapped[str] = mapped_column(Text)
    changed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
