"""Staff work on accounts: finding them, changing roles, and fixing student IDs.

Every change and its change log row are saved in one transaction.
Error texts never hold emails, names, or student IDs.

Locks: the caller's profile and the changed profile are locked together, in the
order of their IDs, so two staff members changing each other never wait forever.
The borrow flow locks one profile first too, so a student cannot make a new
request while their role is being changed.
"""

import uuid

from sqlalchemy import Row, Select, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, aliased

from app.models.profile import Profile, Role
from app.models.profile_change import ChangedField, ProfileChange
from app.models.transaction import HOLDING, Transaction
from app.services.borrowing import refuse
from app.services.profiles import STUDENT_ID_CONSTRAINT, StudentIdTakenError

STAFF_ROLES = (Role.LIBRARIAN, Role.ADMIN)


class AccountNotFoundError(Exception):
    """No account with this ID, or not one the caller may see."""


class OwnRoleError(Exception):
    """An admin tried to change their own role."""


class SameValueError(Exception):
    """The account already has this role or student ID."""


class HoldingBooksError(Exception):
    """The student still has requested, ready, or borrowed books."""


class NotAStudentError(Exception):
    """Only a student account has a student ID to fix."""


class CallerChangedError(Exception):
    """The caller's own role or status changed while this request waited."""


def visible_accounts(caller: Profile) -> Select:
    """Admins see every account. Librarians see only students."""
    query = select(Profile)
    if caller.role != Role.ADMIN:
        query = query.where(Profile.role == Role.STUDENT)
    return query


def search_accounts(
    db: Session, caller: Profile, q: str | None, page: int, page_size: int
) -> tuple[list[Profile], int]:
    """One page of accounts whose name, email, or student ID holds `q`."""
    query = visible_accounts(caller)
    if q:
        # autoescape makes % and _ ordinary characters.
        query = query.where(
            or_(
                Profile.name.icontains(q, autoescape=True),
                Profile.email.icontains(q, autoescape=True),
                Profile.student_id.icontains(q, autoescape=True),
            )
        )
    total = db.scalar(select(func.count()).select_from(query.subquery()))
    items = db.scalars(
        query.order_by(Profile.name.asc().nulls_last(), Profile.email, Profile.id)
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    return list(items), total


def lock_caller_and_target(
    db: Session, caller_id: uuid.UUID, target_id: uuid.UUID
) -> tuple[Profile, Profile]:
    """Lock both rows in ID order and read them again. The target may be missing."""
    rows = db.scalars(
        select(Profile)
        .where(Profile.id.in_({caller_id, target_id}))
        .order_by(Profile.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).all()
    by_id = {row.id: row for row in rows}
    if target_id not in by_id:
        refuse(db, AccountNotFoundError())
    return by_id[caller_id], by_id[target_id]


def check_caller(db: Session, caller: Profile, roles: tuple[Role, ...]) -> None:
    """The caller may have been changed by someone else while this request waited."""
    if caller.role not in roles or not caller.is_active:
        refuse(db, CallerChangedError())


def holds_books(db: Session, profile_id: uuid.UUID) -> bool:
    return db.scalar(
        select(
            select(Transaction.id)
            .where(Transaction.profile_id == profile_id, Transaction.status.in_(HOLDING))
            .exists()
        )
    )


def save_change(
    db: Session,
    target: Profile,
    caller: Profile,
    field: ChangedField,
    old_value: str | None,
    new_value: str,
    reason: str,
) -> Profile:
    db.add(
        ProfileChange(
            profile_id=target.id,
            changed_by=caller.id,
            field=field,
            old_value=old_value,
            new_value=new_value,
            reason=reason,
        )
    )
    try:
        db.commit()
    except IntegrityError as error:
        db.rollback()
        if error.orig.diag.constraint_name == STUDENT_ID_CONSTRAINT:
            raise StudentIdTakenError from None
        raise
    return target


def change_role(
    db: Session, admin: Profile, target_id: uuid.UUID, new_role: Role, reason: str
) -> Profile:
    """An admin gives another account a new role."""
    # Checked first, so an admin can never remove the last admin: the caller stays one.
    if target_id == admin.id:
        raise OwnRoleError
    caller, target = lock_caller_and_target(db, admin.id, target_id)
    check_caller(db, caller, (Role.ADMIN,))
    if target.role == new_role:
        refuse(db, SameValueError())
    # A student who moves away would lose the My Borrowings page, and as a
    # librarian could handle their own records. Close the records first.
    if target.role == Role.STUDENT and holds_books(db, target.id):
        refuse(db, HoldingBooksError())

    old_role = target.role
    target.role = new_role
    return save_change(db, target, caller, ChangedField.ROLE, old_role, new_role, reason)


def fix_student_id(
    db: Session, staff: Profile, target_id: uuid.UUID, student_id: str, reason: str
) -> Profile:
    """A librarian or an admin corrects a student's ID."""
    caller, target = lock_caller_and_target(db, staff.id, target_id)
    check_caller(db, caller, STAFF_ROLES)
    if target.role != Role.STUDENT:
        # A librarian may not even know a staff account exists.
        refuse(db, AccountNotFoundError() if caller.role != Role.ADMIN else NotAStudentError())
    if target.student_id == student_id:
        refuse(db, SameValueError())

    old_id = target.student_id
    target.student_id = student_id
    return save_change(db, target, caller, ChangedField.STUDENT_ID, old_id, student_id, reason)


def list_changes(db: Session, page: int, page_size: int) -> tuple[list[Row], int]:
    """One page of the change log, newest first."""
    account = aliased(Profile)
    staff = aliased(Profile)
    total = db.scalar(select(func.count()).select_from(ProfileChange))
    rows = db.execute(
        select(
            ProfileChange,
            account.name.label("account_name"),
            account.email.label("account_email"),
            staff.name.label("staff_name"),
            staff.email.label("staff_email"),
        )
        .join(account, ProfileChange.profile_id == account.id)
        .join(staff, ProfileChange.changed_by == staff.id)
        .order_by(ProfileChange.changed_at.desc(), ProfileChange.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    return list(rows), total
