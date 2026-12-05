"""Days and deadlines: when a pickup closes and when a book is late.

Days are Philippine days. A deadline is the end of its day.
"""

from datetime import UTC, date, datetime, time, timedelta, timezone

from sqlalchemy import update
from sqlalchemy.orm import Session

from app.models.transaction import Status, Transaction

# The Philippines has no summer time, so a fixed difference is enough.
PHILIPPINE_TIME = timezone(timedelta(hours=8))
END_OF_DAY = time(23, 59, 59)


def philippine_day(moment: datetime) -> date:
    return moment.astimezone(PHILIPPINE_TIME).date()


def end_of_day(day: date) -> datetime:
    return datetime.combine(day, END_OF_DAY, PHILIPPINE_TIME)


def pickup_deadline(ready_at: datetime, pickup_days: int) -> datetime:
    """The last moment a record marked ready at `ready_at` may be picked up."""
    return end_of_day(philippine_day(ready_at) + timedelta(days=pickup_days))


def expiry_cutoff(now: datetime, pickup_days: int) -> datetime:
    """Records marked ready before this moment are past their deadline."""
    oldest_open_day = philippine_day(now) - timedelta(days=pickup_days)
    return datetime.combine(oldest_open_day, time.min, PHILIPPINE_TIME)


def is_overdue(record: Transaction, now: datetime) -> bool:
    """A book that is still out after the end of its due date."""
    return record.status == Status.BORROWED and record.due_at is not None and now > record.due_at


def expire_old_pickups(db: Session, pickup_days: int, now: datetime | None = None) -> None:
    """Save every pickup that is past its deadline as `Expired`, which frees the copy.

    Run this before borrow records or copy counts are read or changed. It saves on
    its own, so the record locks it takes are gone before any other lock is taken.
    A record that another action is changing is checked again after that action,
    so a book handed over in the meantime stays `Borrowed`.
    """
    cutoff = expiry_cutoff(now or datetime.now(UTC), pickup_days)
    db.execute(
        update(Transaction)
        .where(Transaction.status == Status.READY, Transaction.ready_at < cutoff)
        .values(status=Status.EXPIRED)
    )
    db.commit()
