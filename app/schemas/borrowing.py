from datetime import date, datetime
from typing import Annotated

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, StringConstraints

from app.models.transaction import Status
from app.schemas.book import MAX_TEXT_LENGTH, clean_text
from app.schemas.profile import StudentId


# The largest number the ID column can hold.
RowNumber = Annotated[int, Field(ge=1, le=2_147_483_647)]

Reason = Annotated[
    str, BeforeValidator(clean_text), StringConstraints(min_length=1, max_length=MAX_TEXT_LENGTH)
]


class BorrowRequestCreate(BaseModel):
    """One book for each request. The student is always the caller."""

    model_config = ConfigDict(extra="forbid")

    book_id: RowNumber


class BorrowedBook(BaseModel):
    id: int
    title: str
    author: str
    cover_id: int | None


class BorrowOut(BaseModel):
    """One borrow record, as its student sees it."""

    id: int
    status: Status
    created_at: datetime
    requested_at: datetime | None
    ready_at: datetime | None
    borrowed_at: datetime | None
    due_at: datetime | None
    returned_at: datetime | None
    reason: str | None
    # The last moment to pick the book up. Only while `Ready for pickup`.
    pickup_until: datetime | None
    # A book that is still out after its due date.
    is_overdue: bool
    book: BorrowedBook


class BorrowPage(BaseModel):
    items: list[BorrowOut]
    total: int
    page: int
    page_size: int


class RejectCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: Reason


class HandoverCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # A day in the Philippines. Left out, the usual number of days is used.
    due_date: date | None = None


class StudentFind(BaseModel):
    """Sent in the body, so a student ID is never part of a web address."""

    model_config = ConfigDict(extra="forbid")

    student_id: StudentId


class WalkInCreate(HandoverCreate):
    student_id: StudentId
    book_id: RowNumber


class StudentBrief(BaseModel):
    """What staff see about a student. No email."""

    name: str | None
    student_id: str | None


class StaffBorrowOut(BorrowOut):
    student: StudentBrief


class StaffBorrowPage(BaseModel):
    items: list[StaffBorrowOut]
    total: int
    page: int
    page_size: int


class StudentFound(StudentBrief):
    is_active: bool
    # Only the records that hold a copy.
    records: list[BorrowOut]

