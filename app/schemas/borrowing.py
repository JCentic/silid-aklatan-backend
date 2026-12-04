from datetime import datetime
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field

from app.models.transaction import Status


class BorrowRequestCreate(BaseModel):
    """One book for each request. The student is always the caller."""

    model_config = ConfigDict(extra="forbid")

    # The largest number the ID column can hold.
    book_id: Annotated[int, Field(ge=1, le=2_147_483_647)]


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
    book: BorrowedBook


class BorrowPage(BaseModel):
    items: list[BorrowOut]
    total: int
    page: int
    page_size: int
