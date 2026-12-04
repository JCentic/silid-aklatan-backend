"""The signed-in user's own profile."""

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.dependencies import (
    get_current_user,
    get_db,
    get_existing_profile,
    get_user_id,
    require_role,
)
from app.models.profile import Profile, Role
from app.schemas.auth import AuthenticatedUser
from app.schemas.profile import ProfileOut, StudentIdUpdate
from app.services import profiles

router = APIRouter(prefix="/me", tags=["me"])


def to_response(profile: Profile) -> ProfileOut:
    return ProfileOut(
        user_id=profile.id,
        email=profile.email,
        name=profile.name,
        role=profile.role,
        student_id=profile.student_id,
        needs_student_id=profile.role == Role.STUDENT and profile.student_id is None,
    )


@router.get(
    "",
    responses={
        401: {"description": "Not authenticated or invalid token"},
        403: {"description": "Wrong email domain, or the account is not active"},
        409: {"description": "Another account already uses this email"},
    },
)
def read_my_profile(
    user: AuthenticatedUser = Depends(get_current_user),
    existing: Profile | None = Depends(get_existing_profile),
    db: Session = Depends(get_db),
) -> ProfileOut:
    """Return the caller's profile. The first call creates it."""
    if existing is not None:
        return to_response(existing)
    try:
        profile = profiles.get_or_create_profile(db, get_user_id(user), user.email, user.name)
    except profiles.EmailTakenError:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "Another account already uses this email. Ask an administrator.",
        ) from None
    return to_response(profile)


@router.put(
    "/student-id",
    responses={
        401: {"description": "Not authenticated or invalid token"},
        403: {"description": "Not an active student"},
        409: {"description": "No profile yet, already saved, or used by another account"},
    },
)
def save_my_student_id(
    body: StudentIdUpdate,
    profile: Profile = Depends(require_role(Role.STUDENT)),
    db: Session = Depends(get_db),
) -> ProfileOut:
    """Save the caller's student ID, one time only."""
    try:
        updated = profiles.set_student_id(db, profile.id, body.student_id)
    except profiles.StudentIdAlreadySetError:
        raise HTTPException(status.HTTP_409_CONFLICT, "Your student ID is already saved") from None
    except profiles.StudentIdTakenError:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "This student ID is already used by another account"
        ) from None
    return to_response(updated)
