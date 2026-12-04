import uuid
from datetime import datetime
from enum import StrEnum

from sqlalchemy import CheckConstraint, DateTime, Text, UniqueConstraint, func, text
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class Role(StrEnum):
    STUDENT = "student"
    LIBRARIAN = "librarian"
    ADMIN = "admin"


class Profile(Base):
    """One per account."""

    __tablename__ = "profiles"
    __table_args__ = (
        UniqueConstraint("email", name="uq_profiles_email"),
        UniqueConstraint("student_id", name="uq_profiles_student_id"),
        CheckConstraint("role IN ('student', 'librarian', 'admin')", name="ck_profiles_role"),
    )

    # The Supabase user ID, from the token.
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(Text)  # Saved in small letters.
    name: Mapped[str | None] = mapped_column(Text)  # For display only.
    role: Mapped[str] = mapped_column(Text, server_default=Role.STUDENT.value)
    student_id: Mapped[str | None] = mapped_column(Text)
    is_active: Mapped[bool] = mapped_column(server_default=text("true"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
