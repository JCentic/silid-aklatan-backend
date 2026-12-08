"""Staff work on accounts. Librarians and admins find accounts and fix student IDs.
Only admins change roles and read the change log.
"""

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.dependencies import get_db, require_admin, require_staff
from app.models.profile import Profile
from app.schemas.account import (
    AccountOut,
    AccountPage,
    AccountSearch,
    ChangeOut,
    ChangePage,
    RoleChange,
    StudentIdFix,
)
from app.services import accounts
from app.services.profiles import StudentIdTakenError

SIGN_IN_ERRORS = {
    401: {"description": "Not authenticated or invalid token"},
    409: {"description": "No profile yet, or the change is refused"},
}
NOT_FOUND = {404: {"description": "Account not found"}}

# The checks are on the routers, so no path can be added without one.
staff = APIRouter(
    tags=["accounts"],
    dependencies=[Depends(require_staff)],
    responses=SIGN_IN_ERRORS | {403: {"description": "Not active staff"}},
)
admin = APIRouter(
    tags=["accounts"],
    dependencies=[Depends(require_admin)],
    responses=SIGN_IN_ERRORS | {403: {"description": "Not an active admin"}},
)

ERRORS: dict[type[Exception], tuple[int, str]] = {
    accounts.AccountNotFoundError: (status.HTTP_404_NOT_FOUND, "Account not found"),
    accounts.OwnRoleError: (status.HTTP_409_CONFLICT, "You cannot change your own role"),
    accounts.SameValueError: (status.HTTP_409_CONFLICT, "The account already has this value"),
    accounts.HoldingBooksError: (
        status.HTTP_409_CONFLICT,
        "This student still has requested, ready, or borrowed books. Close them first.",
    ),
    accounts.NotAStudentError: (
        status.HTTP_409_CONFLICT,
        "Only a student account has a student ID",
    ),
    accounts.CallerChangedError: (
        status.HTTP_403_FORBIDDEN,
        "Your own role changed. Please sign in again.",
    ),
    StudentIdTakenError: (
        status.HTTP_409_CONFLICT,
        "This student ID is already used by another account",
    ),
}


@contextmanager
def account_errors() -> Iterator[None]:
    """Turn the account rules' errors into answers."""
    try:
        yield
    except tuple(ERRORS) as error:
        raise HTTPException(*ERRORS[type(error)]) from None


def to_account(profile: Profile) -> AccountOut:
    return AccountOut(
        user_id=profile.id,
        email=profile.email,
        name=profile.name,
        role=profile.role,
        student_id=profile.student_id,
        is_active=profile.is_active,
    )


@staff.post("/accounts/search")
def search_accounts(
    body: AccountSearch,
    caller: Profile = Depends(require_staff),
    db: Session = Depends(get_db),
) -> AccountPage:
    """Find accounts by part of a name, email, or student ID.

    Admins see every account. Librarians see only students.
    """
    items, total = accounts.search_accounts(db, caller, body.q, body.page, body.page_size)
    return AccountPage(
        items=[to_account(item) for item in items],
        total=total,
        page=body.page,
        page_size=body.page_size,
    )


@staff.put("/accounts/{user_id}/student-id", responses=NOT_FOUND)
def fix_student_id(
    user_id: uuid.UUID,
    body: StudentIdFix,
    caller: Profile = Depends(require_staff),
    db: Session = Depends(get_db),
) -> AccountOut:
    """Correct a student's ID. The change and its reason go into the change log."""
    with account_errors():
        profile = accounts.fix_student_id(db, caller, user_id, body.student_id, body.reason)
        return to_account(profile)


@admin.put("/accounts/{user_id}/role", responses=NOT_FOUND)
def change_role(
    user_id: uuid.UUID,
    body: RoleChange,
    caller: Profile = Depends(require_admin),
    db: Session = Depends(get_db),
) -> AccountOut:
    """Give another account a new role. It takes effect on that user's next request."""
    with account_errors():
        return to_account(accounts.change_role(db, caller, user_id, body.role, body.reason))


@admin.get("/account-changes")
def list_changes(
    page: Annotated[int, Query(ge=1, le=100_000)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
    db: Session = Depends(get_db),
) -> ChangePage:
    """Every role change and student ID fix, newest first."""
    rows, total = accounts.list_changes(db, page, page_size)
    return ChangePage(
        items=[
            ChangeOut(
                id=row.ProfileChange.id,
                account={
                    "user_id": row.ProfileChange.profile_id,
                    "name": row.account_name,
                    "email": row.account_email,
                },
                changed_by={
                    "user_id": row.ProfileChange.changed_by,
                    "name": row.staff_name,
                    "email": row.staff_email,
                },
                field=row.ProfileChange.field,
                old_value=row.ProfileChange.old_value,
                new_value=row.ProfileChange.new_value,
                reason=row.ProfileChange.reason,
                changed_at=row.ProfileChange.changed_at,
            )
            for row in rows
        ],
        total=total,
        page=page,
        page_size=page_size,
    )
