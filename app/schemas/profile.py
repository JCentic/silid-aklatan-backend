import uuid
from typing import Annotated

from pydantic import BaseModel, StringConstraints

from app.models.profile import Role

# A loose rule until the real DNSC format is confirmed.
StudentId = Annotated[str, StringConstraints(strip_whitespace=True, pattern=r"^[0-9-]{4,20}$")]


class StudentIdUpdate(BaseModel):
    student_id: StudentId


class ProfileOut(BaseModel):
    """A user's own profile."""

    user_id: uuid.UUID
    email: str
    name: str | None
    role: Role
    student_id: str | None
    needs_student_id: bool
