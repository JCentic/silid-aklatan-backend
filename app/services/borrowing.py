"""The borrow rules. Who may call these is checked by the router.

Anything that changes borrow records locks rows first, always in this order:
the student's profile, then the book, then the record. Keeping one order means
two requests cannot block each other forever.
"""

import uuid
from typing import NoReturn

from sqlalchemy import Row, Select, func, select
from sqlalchemy.orm import Session

from app.models.book import Book
from app.models.profile import Profile, Role
from app.models.transaction import HOLDING, WAITING, Status, Transaction
from app.services.books import BookNotFoundError

# How many books one student can hold at a time.
MAX_HELD = 3


class NotAnActiveStudentError(Exception):
    """The account changed while the request was waiting."""


class StudentIdMissingError(Exception):
    pass


class AlreadyHoldingError(Exception):
    """The student already holds this title."""


class LimitReachedError(Exception):
    """The student already holds as many books as allowed."""


class NoCopyLeftError(Exception):
    pass


class BorrowNotFoundError(Exception):
    """There is no such record for this student."""


class CannotCancelError(Exception):
    """The record is past the point where its student can drop it."""


def refuse(db: Session, error: Exception) -> NoReturn:
    """Let go of the locks, then report why."""
    db.rollback()
    raise error


def lock_student(db: Session, profile_id: uuid.UUID) -> Profile:
    """Lock the student's row, so their requests are handled one at a time."""
    # The sign-in check already read this row, so it must be read again.
    profile = db.scalars(
        select(Profile)
        .where(Profile.id == profile_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).one()
    if profile.role != Role.STUDENT or not profile.is_active:
        refuse(db, NotAnActiveStudentError())
    return profile


def request_book(db: Session, profile_id: uuid.UUID, book_id: int) -> Row:
    """Make one `Requested` record, if every rule allows it."""
    student = lock_student(db, profile_id)
    if student.student_id is None:
        refuse(db, StudentIdMissingError())

    # Lock the book, so two students cannot both take the last copy. Only plain
    # columns are read here: a count in the same query could be out of date
    # after waiting for the lock.
    book = db.execute(
        select(Book.is_retired, Book.copies_total).where(Book.id == book_id).with_for_update()
    ).one_or_none()
    if book is None or book.is_retired:
        refuse(db, BookNotFoundError())

    # Counted only now that both locks are held.
    held = db.scalars(
        select(Transaction.book_id).where(
            Transaction.profile_id == profile_id, Transaction.status.in_(HOLDING)
        )
    ).all()
    if book_id in held:
        refuse(db, AlreadyHoldingError())
    if len(held) >= MAX_HELD:
        refuse(db, LimitReachedError())
    taken = db.scalar(
        select(func.count())
        .select_from(Transaction)
        .where(Transaction.book_id == book_id, Transaction.status.in_(HOLDING))
    )
    if taken >= book.copies_total:
        refuse(db, NoCopyLeftError())

    record = Transaction(
        profile_id=profile_id,
        book_id=book_id,
        status=Status.REQUESTED,
        requested_at=func.now(),
    )
    db.add(record)
    db.commit()
    return get_record(db, record.id)


def cancel_request(db: Session, profile_id: uuid.UUID, record_id: int) -> Row:
    """Drop the caller's own waiting record. Doing it twice changes nothing."""
    lock_student(db, profile_id)
    record = db.scalars(
        select(Transaction)
        .where(Transaction.id == record_id, Transaction.profile_id == profile_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).one_or_none()
    if record is None:
        refuse(db, BorrowNotFoundError())
    if record.status != Status.CANCELLED:
        if record.status not in WAITING:
            refuse(db, CannotCancelError())
        record.status = Status.CANCELLED
    db.commit()
    return get_record(db, record_id)


def records_with_books() -> Select:
    """Each record together with the book details a student is shown."""
    return select(Transaction, Book.title, Book.author, Book.cover_id).join(
        Book, Book.id == Transaction.book_id
    )


def get_record(db: Session, record_id: int) -> Row:
    return db.execute(records_with_books().where(Transaction.id == record_id)).one()


def list_borrowings(
    db: Session, profile_id: uuid.UUID, page: int, page_size: int, *, active_only: bool = False
) -> tuple[list[Row], int]:
    """One page of a student's own records, newest first, and how many there are."""
    filters = [Transaction.profile_id == profile_id]
    if active_only:
        filters.append(Transaction.status.in_(HOLDING))

    total = db.scalar(select(func.count()).select_from(Transaction).where(*filters))
    rows = db.execute(
        records_with_books()
        .where(*filters)
        .order_by(Transaction.created_at.desc(), Transaction.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    return list(rows), total
