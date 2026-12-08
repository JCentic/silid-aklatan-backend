"""Finding accounts, changing roles, fixing student IDs, and the change log."""

import uuid
from datetime import datetime
from typing import Annotated

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, StringConstraints

from app.models.profile import Role
from app.models.profile_change import ChangedField
from app.schemas.book import MAX_TEXT_LENGTH, clean_text
from app.schemas.profile import StudentId

# Why staff made a change. It goes into the change log.
ChangeReason = Annotated[
    str, BeforeValidator(clean_text), StringConstraints(min_length=3, max_length=200)
]
PageNumber = Annotated[int, Field(ge=1, le=100_000)]
PageSize = Annotated[int, Field(ge=1, le=100)]


class AccountSearch(BaseModel):
    """Sent in the body, so a student ID is never part of a web address."""

    model_config = ConfigDict(extra="forbid")

    # Part of a name, email, or student ID. Left out, every account the caller may see.
    q: Annotated[
        str | None, BeforeValidator(clean_text), StringConstraints(max_length=MAX_TEXT_LENGTH)
    ] = None
    page: PageNumber = 1
    page_size: PageSize = 20


class RoleChange(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role: Role
    reason: ChangeReason


class StudentIdFix(BaseModel):
    model_config = ConfigDict(extra="forbid")

    student_id: StudentId
    reason: ChangeReason


class AccountOut(BaseModel):
    user_id: uuid.UUID
    email: str
    name: str | None
    role: Role
    student_id: str | None
    is_active: bool


class AccountPage(BaseModel):
    items: list[AccountOut]
    total: int
    page: int
    page_size: int


class ChangePerson(BaseModel):
    user_id: uuid.UUID
    name: str | None
    email: str


class ChangeOut(BaseModel):
    id: int
    account: ChangePerson
    changed_by: ChangePerson
    field: ChangedField
    old_value: str | None
    new_value: str
    reason: str
    changed_at: datetime


class ChangePage(BaseModel):
    items: list[ChangeOut]
    total: int
    page: int
    page_size: int
