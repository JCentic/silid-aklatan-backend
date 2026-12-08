"""Staff answer requests, hand books over, and record walk-ins and returns."""

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy import Row
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.dependencies import expire_pickups, get_db, require_librarian, require_staff
from app.routers.borrowing import RecordId, to_response
from app.schemas.borrowing import (
    HandoverCreate,
    RejectCreate,
    StaffBorrowOut,
    StaffBorrowPage,
    StudentFind,
    StudentFound,
    WalkInCreate,
)
from app.services import borrowing, staff_borrowing
from app.services.books import BookNotFoundError

SIGN_IN_ERRORS = {401: {"description": "Not authenticated or invalid token"}}

# The checks are on the routers, so no path can be added without one.
# Admins may look at the records on `viewing`. Only librarians use `desk`, which changes them.
viewing = APIRouter(
    tags=["staff borrowing"],
    dependencies=[Depends(require_staff), Depends(expire_pickups)],
    responses=SIGN_IN_ERRORS
    | {
        403: {"description": "Not active staff"},
        409: {"description": "No profile yet"},
    },
)
desk = APIRouter(
    tags=["staff borrowing"],
    dependencies=[Depends(require_librarian), Depends(expire_pickups)],
    responses=SIGN_IN_ERRORS
    | {
        403: {"description": "Not an active librarian"},
        409: {"description": "No profile yet, or a borrow rule refuses this"},
    },
)

NOT_FOUND = {404: {"description": "Not found"}}

ERRORS: dict[type[Exception], tuple[int, str]] = {
    borrowing.BorrowNotFoundError: (status.HTTP_404_NOT_FOUND, "Borrow record not found"),
    staff_borrowing.StudentNotFoundError: (
        status.HTTP_404_NOT_FOUND,
        "No student with this student ID",
    ),
    BookNotFoundError: (status.HTTP_404_NOT_FOUND, "Book not found"),
    staff_borrowing.InactiveStudentError: (
        status.HTTP_409_CONFLICT,
        "This account is not an active student",
    ),
    staff_borrowing.NotRequestedError: (
        status.HTTP_409_CONFLICT,
        "Only a requested record can be marked ready",
    ),
    staff_borrowing.CannotRejectError: (status.HTTP_409_CONFLICT, "This record cannot be rejected"),
    staff_borrowing.CannotHandOverError: (
        status.HTTP_409_CONFLICT,
        "This record cannot be handed over",
    ),
    staff_borrowing.BadDueDateError: (
        status.HTTP_409_CONFLICT,
        f"The due date must be from today to {staff_borrowing.MAX_DUE_DAYS} days from today",
    ),
    staff_borrowing.NotBorrowedError: (
        status.HTTP_409_CONFLICT,
        "Only a borrowed record can be returned",
    ),
    borrowing.AlreadyHoldingError: (status.HTTP_409_CONFLICT, "The student already has this book"),
    borrowing.LimitReachedError: (
        status.HTTP_409_CONFLICT,
        f"The student already has {borrowing.MAX_HELD} books",
    ),
    borrowing.NoCopyLeftError: (status.HTTP_409_CONFLICT, "No copy of this book is left"),
    borrowing.OverdueError: (status.HTTP_409_CONFLICT, "The student has an overdue book"),
}


@contextmanager
def staff_errors() -> Iterator[None]:
    """Turn the borrow rules' errors into answers."""
    try:
        yield
    except tuple(ERRORS) as error:
        raise HTTPException(*ERRORS[type(error)]) from None


def to_staff_response(row: Row) -> StaffBorrowOut:
    return StaffBorrowOut(
        **to_response(row).model_dump(),
        student={"name": row.name, "student_id": row.student_id},
    )


@viewing.get("/borrow-requests")
def list_records(
    record_status: Annotated[
        Literal["Requested", "Ready for pickup", "Borrowed", "Returned", "Expired"],
        Query(alias="status"),
    ] = "Requested",
    page: Annotated[int, Query(ge=1, le=100_000)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
    db: Session = Depends(get_db),
) -> StaffBorrowPage:
    """Records with one status, oldest first. Returned ones come newest return first."""
    rows, total = staff_borrowing.list_records(db, record_status, page, page_size)
    return StaffBorrowPage(
        items=[to_staff_response(row) for row in rows], total=total, page=page, page_size=page_size
    )


@desk.post("/borrow-requests/{record_id}/ready", responses=NOT_FOUND)
def mark_ready(record_id: RecordId, db: Session = Depends(get_db)) -> StaffBorrowOut:
    """Say that the book is ready for pickup."""
    with staff_errors():
        return to_staff_response(staff_borrowing.mark_ready(db, record_id))


@desk.post("/borrow-requests/{record_id}/reject", responses=NOT_FOUND)
def reject(
    record_id: RecordId, body: RejectCreate, db: Session = Depends(get_db)
) -> StaffBorrowOut:
    """Turn a request down. The student sees the reason."""
    with staff_errors():
        return to_staff_response(staff_borrowing.reject(db, record_id, body.reason))


@desk.post("/borrow-requests/{record_id}/handover", responses=NOT_FOUND)
def hand_over(
    record_id: RecordId,
    body: HandoverCreate | None = None,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> StaffBorrowOut:
    """Give the book to the student. The body may be left out."""
    chosen = body.due_date if body else None
    with staff_errors():
        row = staff_borrowing.hand_over(db, record_id, chosen, settings.borrow_days)
        return to_staff_response(row)


@desk.post("/borrow-requests/{record_id}/return", responses=NOT_FOUND)
def record_return(record_id: RecordId, db: Session = Depends(get_db)) -> StaffBorrowOut:
    """Say that a borrowed book came back."""
    with staff_errors():
        return to_staff_response(staff_borrowing.take_back(db, record_id))


@desk.post("/students/find", responses=NOT_FOUND)
def find_student(body: StudentFind, db: Session = Depends(get_db)) -> StudentFound:
    """One student by their exact student ID, with the books they hold."""
    with staff_errors():
        student = staff_borrowing.find_student(db, body.student_id)
        return StudentFound(
            name=student.name,
            student_id=student.student_id,
            is_active=student.is_active,
            records=[to_response(row) for row in staff_borrowing.held_records(db, student)],
        )


@desk.post(
    "/walk-ins",
    status_code=status.HTTP_201_CREATED,
    responses=NOT_FOUND | {200: {"description": "The student's waiting request was handed over"}},
)
def record_walk_in(
    body: WalkInCreate,
    response: Response,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> StaffBorrowOut:
    """Give a book to a student at the desk."""
    with staff_errors():
        row, new = staff_borrowing.walk_in(
            db, body.student_id, body.book_id, body.due_date, settings.borrow_days
        )
        if not new:
            response.status_code = status.HTTP_200_OK
        return to_staff_response(row)
