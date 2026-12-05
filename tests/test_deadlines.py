"""Pickup expiry and overdue tests. They use the local test database."""

from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.models.transaction import Status
from app.services import borrowing
from app.services.deadlines import PHILIPPINE_TIME, expire_old_pickups, pickup_deadline
from tests.test_auth import USER_ID
from tests.test_borrowing import (
    add_record,
    asks,
    make_extra_student,
    mine,
    sample,
    statuses,
    while_locked,
)
from tests.test_profiles import api  # noqa: F401
from tests.test_staff_borrowing import (
    STUDENT,
    act,
    desk,  # noqa: F401
    find,
    lock_record_row,
    lock_student_row,
    set_status,
    today,
    walk_in,
)


def age(database: Engine, column: str, days: int) -> None:
    """Move the newest record's time into the past (or the future, if negative)."""
    with database.begin() as connection:
        connection.execute(
            text(
                f"UPDATE public.transactions SET {column} = now() - make_interval(days => :days)"
                " WHERE id = (SELECT max(id) FROM public.transactions)"
            ),
            {"days": days},
        )


def ready(database: Engine, book_id: int, days_ago: int = 3, user_id: str = USER_ID) -> None:
    """A record marked ready some days ago. After 3 days it is past the usual deadline."""
    sample(database, book_id, user_id, "Ready for pickup")
    age(database, "ready_at", days_ago)


def borrowed(database: Engine, book_id: int, due_days_ago: int = 1) -> None:
    """A book that is out. By default it was due yesterday."""
    sample(database, book_id, status="Borrowed")
    age(database, "due_at", due_days_ago)


def ask(client: TestClient, book_id: int):
    return client.post("/borrow-requests", json={"book_id": book_id}, headers=STUDENT)


def answer(response) -> tuple[int, str]:
    return response.status_code, response.json()["detail"]


# The pickup deadline


@pytest.mark.parametrize(
    ("ready_at", "last_day"),
    [
        (datetime(2026, 12, 5, 8, 0, tzinfo=UTC), 7),
        (datetime(2026, 12, 5, 15, 59, 59, tzinfo=UTC), 7),
        (datetime(2026, 12, 5, 16, 0, tzinfo=UTC), 8),
    ],
    ids=["afternoon", "before-midnight", "after-midnight"],
)
def test_pickup_closes_at_the_end_of_the_second_day(ready_at: datetime, last_day: int) -> None:
    assert pickup_deadline(ready_at, 2) == datetime(
        2026, 12, last_day, 23, 59, 59, tzinfo=PHILIPPINE_TIME
    )


@pytest.mark.parametrize(
    ("now", "status"),
    [
        (datetime(2026, 12, 7, 23, 59, 59, tzinfo=PHILIPPINE_TIME), "Ready for pickup"),
        (datetime(2026, 12, 8, 0, 0, 0, tzinfo=PHILIPPINE_TIME), "Expired"),
    ],
    ids=["last-moment", "next-day"],
)
def test_a_pickup_expires_after_its_deadline(
    desk: TestClient, database: Engine, now: datetime, status: str  # noqa: F811
) -> None:
    sample(database, 1, status="Ready for pickup")
    with database.begin() as connection:
        connection.execute(
            text("UPDATE public.transactions SET ready_at = '2026-12-05T08:00:00Z'")
        )

    with Session(database) as db:
        expire_old_pickups(db, 2, now)

    assert statuses(database) == [status]


def test_the_pickup_days_are_a_setting(
    desk: TestClient, database: Engine, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    monkeypatch.setattr(get_settings(), "pickup_days", 5)
    ready(database, 1, days_ago=3)

    record = desk.get("/borrow-requests", params={"status": "Ready for pickup"}).json()["items"][0]

    until = datetime.fromisoformat(record["pickup_until"]).astimezone(PHILIPPINE_TIME)
    assert until.date() == today() + timedelta(days=2)


@pytest.mark.parametrize("days", [0, 15])
def test_the_pickup_days_have_limits(days: int) -> None:
    with pytest.raises(ValidationError):
        Settings(
            _env_file=None,
            allowed_origins=[],
            database_url="postgresql+psycopg://user:password@localhost/name",
            supabase_url="https://example.supabase.co",
            pickup_days=days,
        )


@pytest.mark.parametrize("status", [s for s in Status if s != Status.READY])
def test_only_ready_records_expire(
    desk: TestClient, database: Engine, status: Status  # noqa: F811
) -> None:
    sample(database, 1, status=status)
    age(database, "ready_at", 30)

    assert desk.get("/books/1").status_code == 200
    assert statuses(database) == [status]


@pytest.mark.parametrize(
    "use",
    [
        lambda client: client.get("/books"),
        lambda client: client.get("/books/1"),
        lambda client: client.get("/borrow-requests"),
        lambda client: find(client),
        lambda client: client.get("/me/borrowings", headers=STUDENT),
        lambda client: client.post("/books/1/retire"),
    ],
    ids=["search", "read-book", "staff-list", "find-student", "my-borrowings", "retire"],
)
def test_old_pickups_expire_when_the_app_is_used(
    desk: TestClient, database: Engine, use  # noqa: F811
) -> None:
    ready(database, 1)

    assert use(desk).status_code == 200
    assert statuses(database) == ["Expired"]


def test_refused_callers_change_nothing(desk: TestClient, database: Engine) -> None:  # noqa: F811
    ready(database, 1)

    assert desk.get("/borrow-requests", headers=STUDENT).status_code == 403
    desk.headers.pop("Authorization")
    assert desk.get("/books").status_code == 401
    assert statuses(database) == ["Ready for pickup"]


def test_an_expired_record_frees_the_copy(desk: TestClient, database: Engine) -> None:  # noqa: F811
    for number in range(101, 105):
        sample(database, 1, make_extra_student(desk, database, number), "Borrowed")
    ready(database, 1)

    found = desk.get("/books", params={"available_only": True}).json()

    assert 1 in [book["id"] for book in found["items"]]
    assert desk.get("/books/1").json()["copies_available"] == 1


def test_an_expired_record_makes_room_for_the_student(
    desk: TestClient, database: Engine  # noqa: F811
) -> None:
    sample(database, 2)
    sample(database, 3)
    ready(database, 1)

    # The same title again, and the third book again.
    assert ask(desk, 1).status_code == 201
    assert statuses(database) == ["Requested", "Requested", "Expired", "Requested"]


def test_a_walk_in_after_expiry_makes_a_new_record(
    desk: TestClient, database: Engine  # noqa: F811
) -> None:
    ready(database, 1)

    assert walk_in(desk, 1).status_code == 201
    assert statuses(database) == ["Expired", "Borrowed"]


@pytest.mark.parametrize("action", ["ready", "reject", "handover", "return"])
def test_staff_cannot_act_on_an_expired_record(
    desk: TestClient, database: Engine, action: str  # noqa: F811
) -> None:
    ready(database, 1)
    body = {"reason": "No"} if action == "reject" else {}

    assert act(desk, action, **body).status_code == 409
    assert statuses(database) == ["Expired"]


def test_a_student_cannot_cancel_an_expired_record(
    desk: TestClient, database: Engine  # noqa: F811
) -> None:
    ready(database, 1)

    response = desk.post("/borrow-requests/1/cancel", headers=STUDENT)

    assert answer(response) == (409, "This record cannot be cancelled")


def test_retiring_leaves_an_old_pickup_expired(
    desk: TestClient, database: Engine  # noqa: F811
) -> None:
    ready(database, 1)

    desk.post("/books/1/retire")

    assert statuses(database) == ["Expired"]


def test_staff_can_list_expired_records(desk: TestClient, database: Engine) -> None:  # noqa: F811
    ready(database, 1)
    ready(database, 2)

    found = desk.get("/borrow-requests", params={"status": "Expired"}).json()

    assert [item["book"]["id"] for item in found["items"]] == [1, 2]
    assert found["items"][0]["pickup_until"] is None
    assert found["items"][0]["reason"] is None


def test_only_a_ready_record_shows_a_pickup_deadline(
    desk: TestClient, database: Engine  # noqa: F811
) -> None:
    sample(database, 1)

    assert find(desk).json()["records"][0]["pickup_until"] is None
    marked = act(desk, "ready").json()
    until = datetime.fromisoformat(marked["pickup_until"]).astimezone(PHILIPPINE_TIME)
    assert (until.date(), until.hour, until.minute) == (today() + timedelta(days=2), 23, 59)
    assert act(desk, "handover").json()["pickup_until"] is None


# Overdue


@pytest.mark.parametrize(
    ("status", "due_days_ago", "overdue"),
    [
        ("Borrowed", 1, True),
        ("Borrowed", -1, False),
        ("Returned", 1, False),
        ("Requested", 1, False),
    ],
)
def test_records_say_whether_they_are_overdue(
    desk: TestClient, database: Engine, status: str, due_days_ago: int, overdue: bool  # noqa: F811
) -> None:
    sample(database, 1, status=status)
    age(database, "due_at", due_days_ago)

    assert mine(desk, STUDENT)["items"][0]["is_overdue"] is overdue


def test_a_book_due_today_is_not_overdue(desk: TestClient) -> None:  # noqa: F811
    record = walk_in(desk, 1, due_date=today().isoformat()).json()

    assert record["is_overdue"] is False
    assert walk_in(desk, 2).status_code == 201


def test_an_overdue_student_cannot_get_a_book(
    desk: TestClient, database: Engine  # noqa: F811
) -> None:
    sample(database, 2)
    ready(database, 3, days_ago=0)
    borrowed(database, 1)

    assert answer(ask(desk, 4)) == (409, "Return your overdue book first")
    refused = (409, "The student has an overdue book")
    assert answer(walk_in(desk, 4)) == refused
    # Also when the walk-in would hand over a waiting request.
    assert answer(walk_in(desk, 2)) == refused
    assert answer(act(desk, "handover", 1)) == refused
    assert answer(act(desk, "handover", 2)) == refused
    assert statuses(database) == ["Requested", "Ready for pickup", "Borrowed"]


def test_an_overdue_student_can_still_do_the_rest(
    desk: TestClient, database: Engine  # noqa: F811
) -> None:
    sample(database, 2)
    sample(database, 3)
    borrowed(database, 1)

    assert act(desk, "ready", 1).status_code == 200
    assert act(desk, "reject", 2, reason="Damaged").status_code == 200
    assert desk.post("/borrow-requests/1/cancel", headers=STUDENT).status_code == 200
    assert act(desk, "return", 3).status_code == 200


def test_the_block_ends_when_the_late_book_is_returned(
    desk: TestClient, database: Engine  # noqa: F811
) -> None:
    ready(database, 2, days_ago=0)
    borrowed(database, 1)

    assert act(desk, "return", 2).status_code == 200

    assert act(desk, "handover", 1).status_code == 200
    assert ask(desk, 3).status_code == 201


def test_one_students_late_book_does_not_block_another(
    desk: TestClient, database: Engine  # noqa: F811
) -> None:
    borrowed(database, 1)
    make_extra_student(desk, database, 101)

    assert walk_in(desk, 2, student_id="2023-00101").status_code == 201


# Actions at the same moment


def test_a_book_handed_over_while_expiry_waits_stays_borrowed(
    desk: TestClient, database: Engine  # noqa: F811
) -> None:
    ready(database, 1)

    def expire(db: Session) -> None:
        expire_old_pickups(db, 2)

    while_locked(database, lock_record_row(), set_status("Borrowed"), expire)

    assert statuses(database) == ["Borrowed"]


def test_a_request_checks_overdue_after_waiting_for_the_student(
    desk: TestClient, database: Engine  # noqa: F811
) -> None:
    def lend_a_late_book(connection) -> None:
        add_record(connection, 1, status="Borrowed")
        connection.execute(
            text("UPDATE public.transactions SET due_at = now() - interval '1 day'")
        )

    with pytest.raises(borrowing.OverdueError):
        while_locked(database, lock_student_row(), lend_a_late_book, asks(USER_ID, 2))
