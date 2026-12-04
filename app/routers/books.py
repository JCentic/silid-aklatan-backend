"""Catalog management, for librarians and admins only."""

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path, Query, status
from sqlalchemy.orm import Session

from app.dependencies import get_db, require_staff
from app.schemas.book import BookCreate, BookOut, BookPage, BookUpdate
from app.services import books

# The role check is on the router, so no path here can be added without it.
router = APIRouter(
    prefix="/books",
    tags=["books"],
    dependencies=[Depends(require_staff)],
    responses={
        401: {"description": "Not authenticated or invalid token"},
        403: {"description": "Not active staff"},
    },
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


@router.post("", status_code=status.HTTP_201_CREATED, responses=DUPLICATE)
def add_book(body: BookCreate, db: Session = Depends(get_db)) -> BookOut:
    with book_errors():
        return BookOut.model_validate(books.add_book(db, body.title, body.author, body.subject))


@router.get("")
def list_books(
    page: Annotated[int, Query(ge=1, le=100_000)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
    db: Session = Depends(get_db),
) -> BookPage:
    """All books, retired ones too. Search comes in phase 10."""
    items, total = books.list_books(db, page, page_size)
    return BookPage(
        items=[BookOut.model_validate(item) for item in items],
        total=total,
        page=page,
        page_size=page_size,
    )


@router.get("/{book_id}", responses=NOT_FOUND)
def read_book(book_id: BookId, db: Session = Depends(get_db)) -> BookOut:
    with book_errors():
        return BookOut.model_validate(books.get_book(db, book_id))


@router.patch("/{book_id}", responses=NOT_FOUND | DUPLICATE)
def edit_book(book_id: BookId, body: BookUpdate, db: Session = Depends(get_db)) -> BookOut:
    with book_errors():
        changes = body.model_dump(exclude_unset=True)
        return BookOut.model_validate(books.edit_book(db, book_id, changes))


@router.post("/{book_id}/retire", responses=NOT_FOUND)
def retire_book(book_id: BookId, db: Session = Depends(get_db)) -> BookOut:
    with book_errors():
        return BookOut.model_validate(books.set_retired(db, book_id, True))


@router.post("/{book_id}/restore", responses=NOT_FOUND)
def restore_book(book_id: BookId, db: Session = Depends(get_db)) -> BookOut:
    with book_errors():
        return BookOut.model_validate(books.set_retired(db, book_id, False))
