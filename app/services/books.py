"""Rules for the catalog. Who may call these is checked by the router."""

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.book import Book

TITLE_AUTHOR_INDEX = "uq_books_title_author"


class BookNotFoundError(Exception):
    pass


class DuplicateBookError(Exception):
    """Another book, retired or not, has the same title and author."""


def save(db: Session) -> None:
    """Commit, and name the one conflict a caller can cause."""
    try:
        db.commit()
    except IntegrityError as error:
        db.rollback()
        if error.orig.diag.constraint_name == TITLE_AUTHOR_INDEX:
            raise DuplicateBookError from None
        raise


def get_book(db: Session, book_id: int) -> Book:
    book = db.get(Book, book_id)
    if book is None:
        raise BookNotFoundError
    return book


def list_books(db: Session, page: int, page_size: int) -> tuple[list[Book], int]:
    """One page of all books, retired ones too, ordered by title."""
    total = db.scalar(select(func.count()).select_from(Book))
    books = db.scalars(
        select(Book)
        # The ID keeps the order the same between pages.
        .order_by(func.lower(Book.title), Book.id)
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    return list(books), total


def add_book(db: Session, title: str, author: str, subject: str) -> Book:
    book = Book(title=title, author=author, subject=subject)
    db.add(book)
    save(db)
    return book


def edit_book(db: Session, book_id: int, changes: dict[str, str]) -> Book:
    book = get_book(db, book_id)
    for name, value in changes.items():
        setattr(book, name, value)
    save(db)
    return book


def set_retired(db: Session, book_id: int, retired: bool) -> Book:
    """Retire or restore. Doing it twice changes nothing."""
    # Phase 11: retiring must also reject the book's waiting requests.
    book = get_book(db, book_id)
    book.is_retired = retired
    save(db)
    return book
