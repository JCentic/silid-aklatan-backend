import uuid
from datetime import datetime
from enum import StrEnum

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    Text,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class Status(StrEnum):
    """The borrow flow in docs/plans/01-actors-and-roles.md."""

    REQUESTED = "Requested"
    READY = "Ready for pickup"
    BORROWED = "Borrowed"
    RETURNED = "Returned"
    CANCELLED = "Cancelled"
    REJECTED = "Rejected"
    EXPIRED = "Expired"
    VOIDED = "Voided"


# A record in one of these holds a copy. All the others have freed it.
HOLDING = (Status.REQUESTED, Status.READY, Status.BORROWED)
# The book has not left the library yet, so the record can still be dropped.
WAITING = (Status.REQUESTED, Status.READY)


def in_list(statuses: tuple[Status, ...]) -> str:
    """A SQL condition on the status, for the table's rules."""
    return "status IN (" + ", ".join(f"'{status.value}'" for status in statuses) + ")"


class Transaction(Base):
    """One borrow record: one student and one book. Records are never deleted."""

    __tablename__ = "transactions"
    __table_args__ = (
        CheckConstraint(in_list(tuple(Status)), name="ck_transactions_status"),
        # A student can hold only one copy of a title, even if a check is missed.
        Index(
            "uq_transactions_holding",
            "profile_id",
            "book_id",
            unique=True,
            postgresql_where=text(in_list(HOLDING)),
        ),
        # For counting the copies of a book that are held.
        Index("ix_transactions_book_holding", "book_id", postgresql_where=text(in_list(HOLDING))),
        # For one student's records, newest first.
        Index("ix_transactions_profile_created", "profile_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(Identity(), primary_key=True)
    profile_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("profiles.id", name="fk_transactions_profile_id")
    )
    book_id: Mapped[int] = mapped_column(ForeignKey("books.id", name="fk_transactions_book_id"))
    status: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    requested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ready_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    borrowed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    returned_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    reason: Mapped[str | None] = mapped_column(Text)  # Why it was rejected or voided.
