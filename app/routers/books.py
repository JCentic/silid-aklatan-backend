"""The catalog. Every active account may read it. Only librarians change it."""

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path, Query, status
from sqlalchemy.orm import Session

from app.dependencies import expire_pickups, get_current_profile, get_db, require_librarian
from app.models.book import Subject
from app.models.profile import Profile, Role
from app.schemas.book import (
    MAX_TEXT_LENGTH,
    BookCreate,
    BookOut,
    BookPage,
    BookUpdate,
    SearchText,
)
from app.services import books

SIGN_IN_ERRORS = {
    401: {"description": "Not authenticated or invalid token"},
    409: {"description": "No profile yet"},
}

# The checks are on the routers, so no path can be added without one.
# Reading goes on `reading`. Anything that changes the catalog goes on `managing`.
reading = APIRouter(
    prefix="/books",
    tags=["books"],
    dependencies=[Depends(get_current_profile), Depends(expire_pickups)],
    responses=SIGN_IN_ERRORS | {403: {"description": "Not an active school account"}},
)
managing = APIRouter(
    prefix="/books",
    tags=["books"],
    dependencies=[Depends(require_librarian), Depends(expire_pickups)],
    responses=SIGN_IN_ERRORS | {403: {"description": "Not an active librarian"}},
)

# The largest number the ID column can hold.
BookId = Annotated[int, Path(ge=1, le=2_147_483_647)]

NOT_FOUND = {404: {"description": "Book not found"}}
DUPLICATE = {409: {"description": "A book with this title and author already exists"}}


@contextmanager
def book_errors() -> Iterator[None]:
    """Turn the catalog's errors into answers."""
    try:
        yield
    except books.BookNotFoundError:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Book not found") from None
    except books.DuplicateBookError:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "A book with this title and author already exists"
        ) from None


def sees_retired(profile: Profile = Depends(get_current_profile)) -> bool:
    """Only staff (librarians and admins) see retired books."""
    return profile.role in (Role.LIBRARIAN, Role.ADMIN)


@reading.get("")
def search_books(
    q: Annotated[SearchText, Query(max_length=MAX_TEXT_LENGTH)] = None,
    subject: Subject | None = None,
    available_only: bool = False,
    page: Annotated[int, Query(ge=1, le=100_000)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
    include_retired: bool = Depends(sees_retired),
    db: Session = Depends(get_db),
) -> BookPage:
    """Search by title or author (`q`) and subject. Students never get retired books."""
    items, total = books.search_books(
        db,
        page,
        page_size,
        include_retired=include_retired,
        q=q,
        subject=subject,
        available_only=available_only,
    )
    return BookPage(
        items=[BookOut.model_validate(item) for item in items],
        total=total,
        page=page,
        page_size=page_size,
    )


@reading.get("/{book_id}", responses=NOT_FOUND)
def read_book(
    book_id: BookId,
    include_retired: bool = Depends(sees_retired),
    db: Session = Depends(get_db),
) -> BookOut:
    with book_errors():
        book = books.get_book(db, book_id, include_retired=include_retired)
        return BookOut.model_validate(book)


@managing.post("", status_code=status.HTTP_201_CREATED, responses=DUPLICATE)
def add_book(body: BookCreate, db: Session = Depends(get_db)) -> BookOut:
    with book_errors():
        return BookOut.model_validate(books.add_book(db, body.title, body.author, body.subject))


@managing.patch("/{book_id}", responses=NOT_FOUND | DUPLICATE)
def edit_book(book_id: BookId, body: BookUpdate, db: Session = Depends(get_db)) -> BookOut:
    with book_errors():
        changes = body.model_dump(exclude_unset=True)
        return BookOut.model_validate(books.edit_book(db, book_id, changes))


@managing.post("/{book_id}/retire", responses=NOT_FOUND)
def retire_book(book_id: BookId, db: Session = Depends(get_db)) -> BookOut:
    with book_errors():
        return BookOut.model_validate(books.set_retired(db, book_id, True))


@managing.post("/{book_id}/restore", responses=NOT_FOUND)
def restore_book(book_id: BookId, db: Session = Depends(get_db)) -> BookOut:
    with book_errors():
        return BookOut.model_validate(books.set_retired(db, book_id, False))
