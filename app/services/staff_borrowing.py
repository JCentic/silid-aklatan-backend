"""What staff do with borrow records: review, hand over, walk-ins, and returns.

Locks are taken in the same order as in services/borrowing.py: the student's
profile, then the book, then the record. A step may skip a lock it does not
need, but never changes the order.

Old pickups are saved as `Expired` before any of this runs (services/deadlines.py).
A student with a late book gets no other book.
"""

from datetime import UTC, date, datetime, timedelta

from sqlalchemy import Row, Select, func, select
from sqlalchemy.orm import Session

from app.models.book import Book
from app.models.profile import Profile, Role
from app.models.transaction import HOLDING, WAITING, Status, Transaction
from app.services.borrowing import (
    BorrowNotFoundError,
    check_limits,
    check_not_overdue,
    is_active_student,
    lock_book,
    lock_profile,
    lock_record,
    records_with_books,
    refuse,
)
from app.services.deadlines import PHILIPPINE_TIME, end_of_day, philippine_day

# The furthest day staff may choose, counted from the handover day.
MAX_DUE_DAYS = 30


class StudentNotFoundError(Exception):
    pass


class InactiveStudentError(Exception):
    """The account is turned off, or is no longer a student."""


class NotRequestedError(Exception):
    """Only a `Requested` record can be marked ready."""


class CannotRejectError(Exception):
    pass


class CannotHandOverError(Exception):
    pass


class BadDueDateError(Exception):
    pass


class NotBorrowedError(Exception):
    """Only a `Borrowed` record can be returned."""


def due_moment(chosen: date | None, borrow_days: int, now: datetime) -> datetime:
    """The end of the due day, in Philippine time."""
    today = philippine_day(now)
    day = chosen or today + timedelta(days=borrow_days)
    if not today <= day <= today + timedelta(days=MAX_DUE_DAYS):
        raise BadDueDateError
    return end_of_day(day)


def records_for_staff() -> Select:
    return (
        records_with_books()
        .add_columns(Profile.name, Profile.student_id)
        .join(Profile, Profile.id == Transaction.profile_id)
    )


def get_staff_record(db: Session, record_id: int) -> Row:
    return db.execute(records_for_staff().where(Transaction.id == record_id)).one()


def list_records(db: Session, status: str, page: int, page_size: int) -> tuple[list[Row], int]:
    """One page of the records with this status.

    Returned records come newest return first. The others come oldest first.
    """
    if status == Status.RETURNED:
        order = (Transaction.returned_at.desc(), Transaction.id.desc())
    else:
        order = (Transaction.created_at, Transaction.id)
    total = db.scalar(
        select(func.count()).select_from(Transaction).where(Transaction.status == status)
    )
    rows = db.execute(
        records_for_staff()
        .where(Transaction.status == status)
        .order_by(*order)
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    return list(rows), total


def locked_record(db: Session, record_id: int) -> Transaction:
    record = lock_record(db, Transaction.id == record_id)
    if record is None:
        refuse(db, BorrowNotFoundError())
    return record


def mark_ready(db: Session, record_id: int) -> Row:
    """Refused for a record that is already ready, so two staff cannot both do it."""
    record = locked_record(db, record_id)
    if record.status != Status.REQUESTED:
        refuse(db, NotRequestedError())
    record.status = Status.READY
    record.ready_at = datetime.now(UTC)
    db.commit()
    return get_staff_record(db, record_id)


def reject(db: Session, record_id: int, reason: str) -> Row:
    record = locked_record(db, record_id)
    if record.status not in WAITING:
        refuse(db, CannotRejectError())
    record.status = Status.REJECTED
    record.reason = reason
    db.commit()
    return get_staff_record(db, record_id)


def give_out(record: Transaction, now: datetime, due: datetime) -> None:
    record.status = Status.BORROWED
    record.borrowed_at = now
    record.due_at = due


def hand_over(db: Session, record_id: int, due_date: date | None, borrow_days: int) -> Row:
    now = datetime.now(UTC)
    # Read who and what the record is for, so the locks can be taken in order.
    target = db.execute(
        select(Transaction.profile_id, Transaction.book_id).where(Transaction.id == record_id)
    ).one_or_none()
    if target is None:
        refuse(db, BorrowNotFoundError())
    student = lock_profile(db, target.profile_id)
    # Locked, so a retire cannot happen halfway through. A retire that got here
    # first has already rejected the record, which is refused below.
    db.execute(select(Book.id).where(Book.id == target.book_id).with_for_update())
    record = locked_record(db, record_id)
    if record.status not in WAITING:
        refuse(db, CannotHandOverError())
    if not is_active_student(student):
        refuse(db, InactiveStudentError())
    check_not_overdue(db, student.id)
    try:
        due = due_moment(due_date, borrow_days, now)
    except BadDueDateError as error:
        refuse(db, error)
    give_out(record, now, due)
    db.commit()
    return get_staff_record(db, record_id)


def take_back(db: Session, record_id: int) -> Row:
    """Record that the book came back, which frees the copy.

    Nothing about the student or the book is checked, because the book is
    physically here. Only the record is locked: freeing a copy breaks no limit.
    """
    record = locked_record(db, record_id)
    if record.status != Status.BORROWED:
        refuse(db, NotBorrowedError())
    record.status = Status.RETURNED
    record.returned_at = datetime.now(UTC)
    db.commit()
    return get_staff_record(db, record_id)


def find_student(db: Session, student_id: str) -> Profile:
    """The student with exactly this ID."""
    student = db.scalars(
        select(Profile).where(Profile.student_id == student_id, Profile.role == Role.STUDENT)
    ).one_or_none()
    if student is None:
        raise StudentNotFoundError
    return student


def held_records(db: Session, student: Profile) -> list[Row]:
    return list(
        db.execute(
            records_with_books()
            .where(Transaction.profile_id == student.id, Transaction.status.in_(HOLDING))
            .order_by(Transaction.created_at, Transaction.id)
        ).all()
    )


def walk_in(
    db: Session, student_id: str, book_id: int, due_date: date | None, borrow_days: int
) -> tuple[Row, bool]:
    """Give a book to a student at the desk. Also says whether a new record was made.

    A waiting request for the same title is handed over instead of making another.
    """
    now = datetime.now(UTC)
    student = lock_profile(db, find_student(db, student_id).id)
    # The account may have changed while we waited for the lock.
    if student.student_id != student_id or student.role != Role.STUDENT:
        refuse(db, StudentNotFoundError())
    if not student.is_active:
        refuse(db, InactiveStudentError())
    check_not_overdue(db, student.id)
    book = lock_book(db, book_id)
    try:
        due = due_moment(due_date, borrow_days, now)
    except BadDueDateError as error:
        refuse(db, error)

    record = lock_record(
        db,
        Transaction.profile_id == student.id,
        Transaction.book_id == book_id,
        Transaction.status.in_(WAITING),
    )
    new = record is None
    if new:
        check_limits(db, student.id, book_id, book.copies_total)
        record = Transaction(profile_id=student.id, book_id=book_id)
        db.add(record)
    give_out(record, now, due)
    db.commit()
    return get_staff_record(db, record.id), new
