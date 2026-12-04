"""Rules for profiles. Error texts never hold emails, names, or student IDs."""

import uuid

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.profile import Profile

STUDENT_ID_CONSTRAINT = "uq_profiles_student_id"


class EmailTakenError(Exception):
    """Another account's profile already has this email."""


class StudentIdAlreadySetError(Exception):
    """The caller already saved a student ID."""


class StudentIdTakenError(Exception):
    """Another account already has this student ID."""


def get_or_create_profile(db: Session, user_id: uuid.UUID, email: str, name: str | None) -> Profile:
    """Return the caller's profile, making an active student profile the first time."""
    profile = db.get(Profile, user_id)
    if profile is not None:
        return profile

    # "Do nothing on conflict" lets two first requests arrive at the same moment.
    db.execute(
        insert(Profile)
        .values(id=user_id, email=email.lower(), name=name)
        .on_conflict_do_nothing()
    )
    db.commit()

    profile = db.get(Profile, user_id)
    if profile is None:
        # The conflict was the email: a different user ID already uses it.
        raise EmailTakenError
    return profile


def set_student_id(db: Session, user_id: uuid.UUID, student_id: str) -> Profile:
    """Save the caller's student ID. It can be saved only once."""
    # Lock the row, so two requests from one account cannot both save an ID.
    profile = db.scalars(
        select(Profile)
        .where(Profile.id == user_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).one()
    if profile.student_id is not None:
        db.rollback()
        raise StudentIdAlreadySetError

    profile.student_id = student_id
    try:
        db.commit()
    except IntegrityError as error:
        db.rollback()
        if error.orig.diag.constraint_name == STUDENT_ID_CONSTRAINT:
            raise StudentIdTakenError from None
        raise
    return profile
