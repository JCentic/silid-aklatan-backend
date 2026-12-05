"""A student's own borrow requests and records. Staff pages come in phase 13."""

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path, Query, status
from sqlalchemy import Row
from sqlalchemy.orm import Session

from app.config import get_settings
from app.dependencies import expire_pickups, get_db, require_role
from app.models.profile import Profile, Role
from app.models.transaction import Status
from app.schemas.borrowing import BorrowedBook, BorrowOut, BorrowPage, BorrowRequestCreate
from app.services import borrowing
from app.services.books import BookNotFoundError
from app.services.deadlines import is_overdue, pickup_deadline

require_student = require_role(Role.STUDENT)

# The check is on the router, so no path can be added without one.
router = APIRouter(
    tags=["borrowing"],
    dependencies=[Depends(require_student), Depends(expire_pickups)],
    responses={
        401: {"description": "Not authenticated or invalid token"},
        403: {"description": "Not an active student"},
        409: {"description": "No profile yet, or a borrow rule refuses this"},
    },
)

# The largest number the ID column can hold.
RecordId = Annotated[int, Path(ge=1, le=2_147_483_647)]

ERRORS: dict[type[Exception], tuple[int, str]] = {
    borrowing.NotAnActiveStudentError: (status.HTTP_403_FORBIDDEN, "Not allowed"),
    borrowing.StudentIdMissingError: (status.HTTP_409_CONFLICT, "Save your student ID first"),
    BookNotFoundError: (status.HTTP_404_NOT_FOUND, "Book not found"),
    borrowing.AlreadyHoldingError: (status.HTTP_409_CONFLICT, "You already have this book"),
    borrowing.LimitReachedError: (
        status.HTTP_409_CONFLICT,
        f"You can have at most {borrowing.MAX_HELD} books at a time",
    ),
    borrowing.NoCopyLeftError: (status.HTTP_409_CONFLICT, "No copy of this book is left"),
    borrowing.OverdueError: (status.HTTP_409_CONFLICT, "Return your overdue book first"),
    borrowing.BorrowNotFoundError: (status.HTTP_404_NOT_FOUND, "Borrow record not found"),
    borrowing.CannotCancelError: (status.HTTP_409_CONFLICT, "This record cannot be cancelled"),
}


@contextmanager
def borrow_errors() -> Iterator[None]:
    """Turn the borrow rules' errors into answers."""
    try:
        yield
    except tuple(ERRORS) as error:
        raise HTTPException(*ERRORS[type(error)]) from None


def to_response(row: Row) -> BorrowOut:
    record = row.Transaction
    pickup_until = None
    if record.status == Status.READY and record.ready_at is not None:
        pickup_until = pickup_deadline(record.ready_at, get_settings().pickup_days)
    return BorrowOut(
        id=record.id,
        status=record.status,
        created_at=record.created_at,
        requested_at=record.requested_at,
        ready_at=record.ready_at,
        borrowed_at=record.borrowed_at,
        due_at=record.due_at,
        returned_at=record.returned_at,
        reason=record.reason,
        pickup_until=pickup_until,
        is_overdue=is_overdue(record, datetime.now(UTC)),
        book=BorrowedBook(
            id=record.book_id, title=row.title, author=row.author, cover_id=row.cover_id
        ),
    )


@router.post(
    "/borrow-requests",
    status_code=status.HTTP_201_CREATED,
    responses={404: {"description": "Book not found"}},
)
def request_a_book(
    body: BorrowRequestCreate,
    student: Profile = Depends(require_student),
    db: Session = Depends(get_db),
) -> BorrowOut:
    """Request one book. A saved student ID is needed."""
    with borrow_errors():
        return to_response(borrowing.request_book(db, student.id, body.book_id))


@router.post(
    "/borrow-requests/{record_id}/cancel",
    responses={404: {"description": "Borrow record not found"}},
)
def cancel_a_request(
    record_id: RecordId,
    student: Profile = Depends(require_student),
    db: Session = Depends(get_db),
) -> BorrowOut:
    """Cancel your own record while the book has not been handed over."""
    with borrow_errors():
        return to_response(borrowing.cancel_request(db, student.id, record_id))


@router.get("/me/borrowings")
def read_my_borrowings(
    active: bool = False,
    page: Annotated[int, Query(ge=1, le=100_000)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
    student: Profile = Depends(require_student),
    db: Session = Depends(get_db),
) -> BorrowPage:
    """Your own records, newest first. `active` keeps only those holding a copy."""
    rows, total = borrowing.list_borrowings(db, student.id, page, page_size, active_only=active)
    return BorrowPage(
        items=[to_response(row) for row in rows], total=total, page=page, page_size=page_size
    )
