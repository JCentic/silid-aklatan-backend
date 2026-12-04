from typing import Annotated, Any

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StringConstraints,
    model_validator,
)

from app.models.book import Subject

MAX_TEXT_LENGTH = 300


def clean_text(value: Any) -> Any:
    """Trim the ends and make repeated spaces one. The phase 10 import must use this too."""
    if not isinstance(value, str):
        return value
    # PostgreSQL cannot save the zero character.
    return " ".join(value.replace("\x00", "").split())


BookText = Annotated[
    str,
    BeforeValidator(clean_text),
    StringConstraints(min_length=1, max_length=MAX_TEXT_LENGTH),
]


# What someone types in the search box. It is cleaned the same way as a title.
SearchText = Annotated[str | None, BeforeValidator(clean_text)]


class BookCreate(BaseModel):
    # Unknown fields, such as copies_total, are refused.
    model_config = ConfigDict(extra="forbid")

    title: BookText
    author: BookText
    subject: Subject


class BookUpdate(BaseModel):
    """Only the fields that are sent are changed."""

    model_config = ConfigDict(extra="forbid")

    title: BookText | None = None
    author: BookText | None = None
    subject: Subject | None = None

    @model_validator(mode="after")
    def check_something_changes(self) -> "BookUpdate":
        if not self.model_fields_set:
            raise ValueError("send at least one field to change")
        if any(getattr(self, name) is None for name in self.model_fields_set):
            raise ValueError("a field cannot be set to null")
        return self


class ImportedBook(BaseModel):
    """One book in the import data file. Titles follow the same rules as staff input."""

    model_config = ConfigDict(extra="forbid")

    title: BookText
    author: BookText
    subject: Subject
    ol_work_key: Annotated[str, StringConstraints(pattern=r"^/works/OL[0-9]+W$", max_length=50)]
    # The largest number the column can hold.
    cover_id: Annotated[int, Field(strict=True, ge=1, le=2_147_483_647)] | None = None


class BookOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    title: str
    author: str
    subject: str
    copies_total: int
    copies_available: int
    is_retired: bool
    ol_work_key: str | None
    cover_id: int | None


class BookPage(BaseModel):
    items: list[BookOut]
    total: int
    page: int
    page_size: int
