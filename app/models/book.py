from datetime import datetime
from enum import StrEnum

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    Identity,
    Index,
    Text,
    UniqueConstraint,
    func,
    select,
    text,
)
from sqlalchemy.orm import Mapped, column_property, mapped_column

from app.database import Base
from app.models.transaction import HOLDING, Transaction

# Every title is sample stock with this many copies.
COPIES_PER_BOOK = 5


class Subject(StrEnum):
    """The list confirmed in docs/plans/05-open-library-import.md."""

    COMPUTING = "Computing and Information Technology"
    EDUCATION = "Education and Teaching"
    ENGLISH = "English and Literature"
    MATHEMATICS = "Mathematics"
    GENERAL_SCIENCE = "General Science"
    TECHNOLOGY_LIVELIHOOD = "Technology and Livelihood Education"
    PHYSICAL_EDUCATION = "Physical Education and Sports"
    COMMUNICATION = "Communication"
    MARINE = "Marine Biology and Fisheries"
    AGRICULTURE = "Agriculture and Forestry"
    FOOD_TECHNOLOGY = "Food Technology"
    PUBLIC_ADMINISTRATION = "Public Administration"
    CRIMINOLOGY = "Criminology"
    DISASTER_MANAGEMENT = "Disaster Management"
    BUSINESS = "Entrepreneurship and Business"
    SOCIAL_WORK = "Social Work"
    TOURISM = "Tourism and Hospitality"


class Book(Base):
    """One row per title. Books are retired, never deleted."""

    __tablename__ = "books"
    __table_args__ = (
        # The same title and author only once, whatever the capital letters.
        # Extra spaces are removed before saving.
        Index("uq_books_title_author", text("lower(title)"), text("lower(author)"), unique=True),
        UniqueConstraint("ol_work_key", name="uq_books_ol_work_key"),
        CheckConstraint("copies_total > 0", name="ck_books_copies_total"),
    )

    id: Mapped[int] = mapped_column(Identity(), primary_key=True)
    title: Mapped[str] = mapped_column(Text)
    author: Mapped[str] = mapped_column(Text)
    subject: Mapped[str] = mapped_column(Text)
    copies_total: Mapped[int] = mapped_column(server_default=text(str(COPIES_PER_BOOK)))
    is_retired: Mapped[bool] = mapped_column(server_default=text("false"))
    ol_work_key: Mapped[str | None] = mapped_column(Text)  # Empty for books added by hand.
    cover_id: Mapped[int | None]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    # Counted by the database in the same query that reads the books, so a page
    # of books needs no extra query for each one.
    copies_held: Mapped[int] = column_property(
        select(func.count(Transaction.id))
        .where(Transaction.book_id == id, Transaction.status.in_(HOLDING))
        .correlate_except(Transaction)
        .scalar_subquery()
    )

    @property
    def copies_available(self) -> int:
        """The copies a student could still request."""
        return 0 if self.is_retired else max(self.copies_total - self.copies_held, 0)
