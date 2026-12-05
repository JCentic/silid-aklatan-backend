import uuid
from datetime import date

from sqlalchemy import CheckConstraint, ForeignKey
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class ChatUsage(Base):
    """How many chatbot requests a student used on one day. No chat text is saved."""

    __tablename__ = "chat_usage"
    __table_args__ = (CheckConstraint("count >= 0", name="ck_chat_usage_count"),)

    profile_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("profiles.id", name="fk_chat_usage_profile_id"), primary_key=True
    )
    day: Mapped[date] = mapped_column(primary_key=True)  # The Philippine date.
    count: Mapped[int]


class ChatDailyTotal(Base):
    """How many times the AI was called for everyone on one day."""

    __tablename__ = "chat_daily_totals"
    __table_args__ = (CheckConstraint("count >= 0", name="ck_chat_daily_totals_count"),)

    day: Mapped[date] = mapped_column(primary_key=True)  # The UTC date, as Cloudflare counts.
    count: Mapped[int]
