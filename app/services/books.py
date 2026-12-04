"""Rules for the catalog. Who may call these is checked by the router."""

from sqlalchemy import func, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.book import Book
from app.schemas.book import ImportedBook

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


def get_book(db: Session, book_id: int, *, include_retired: bool = True) -> Book:
    """A caller who may not see retired books gets "not found" for one."""
    book = db.get(Book, book_id)
    if book is None or (book.is_retired and not include_retired):
        raise BookNotFoundError
    return book


def search_books(
    db: Session,
    page: int,
    page_size: int,
    *,
    include_retired: bool,
    q: str | None = None,
    subject: str | None = None,
    available_only: bool = False,
) -> tuple[list[Book], int]:
    """One page of the matching books, ordered by title, and how many match in all."""
    filters = []
    # Phase 11: "available only" must also leave out books with every copy taken.
    if available_only or not include_retired:
        filters.append(Book.is_retired.is_(False))
    if subject:
        filters.append(Book.subject == subject)
    if q:
        # autoescape makes % and _ ordinary characters.
        filters.append(
            or_(
                Book.title.icontains(q, autoescape=True),
                Book.author.icontains(q, autoescape=True),
            )
        )

    total = db.scalar(select(func.count()).select_from(Book).where(*filters))
    books = db.scalars(
        select(Book)
        .where(*filters)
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


def add_imported(db: Session, records: list[ImportedBook]) -> int:
    """Add the books that are not saved yet, all together or not at all.

    A saved book is never changed. A record is skipped when its work key, or its
    title and author, is already there, even on a retired or hand-added book.
    """
    added = 0
    for record in records:
        statement = (
            insert(Book)
            .values(**record.model_dump(mode="json"))
            .on_conflict_do_nothing()
            .returning(Book.id)
        )
        if db.scalar(statement) is not None:
            added += 1
    db.commit()
    return added


def set_retired(db: Session, book_id: int, retired: bool) -> Book:
    """Retire or restore. Doing it twice changes nothing."""
    # Phase 11: retiring must also reject the book's waiting requests.
    book = get_book(db, book_id)
    book.is_retired = retired
    save(db)
    return book
