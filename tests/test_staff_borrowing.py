"""Review, handover, walk-in, and return tests. They use the local test database."""

import logging
import uuid
from datetime import UTC, date, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models.transaction import Status
from app.services import books, borrowing, staff_borrowing
from app.services.staff_borrowing import PHILIPPINE_TIME, due_moment
from tests.test_auth import USER_ID, bearer
from tests.test_borrowing import (
    add_books,
    add_record,
    at_once,
    make_extra_student,
    make_student,
    mine,
    sample,
    statuses,
    while_locked,
)
from tests.test_profiles import OTHER_EMAIL, OTHER_ID, api, change, signed_in  # noqa: F401

STUDENT_ID = "2023-00001"
STUDENT = signed_in(USER_ID, "private-student@dnsc.edu.ph")
STAFF_ENDPOINTS = [
    ("GET", "/borrow-requests", None),
    ("POST", "/borrow-requests/1/ready", None),
    ("POST", "/borrow-requests/1/reject", {"reason": "Damaged"}),
    ("POST", "/borrow-requests/1/handover", None),
    ("POST", "/borrow-requests/1/return", None),
    ("POST", "/students/find", {"student_id": STUDENT_ID}),
    ("POST", "/walk-ins", {"student_id": STUDENT_ID, "book_id": 2}),
]


@pytest.fixture
def desk(api: TestClient, database: Engine) -> TestClient:  # noqa: F811
    """A client signed in as a librarian. USER_ID is a student; there are five books."""
    add_books(database, 5)
    make_student(api, database, USER_ID, "private-student@dnsc.edu.ph", 1)
    staff = signed_in(OTHER_ID, OTHER_EMAIL)
    assert api.get("/me", headers=staff).status_code == 200
    change(database, "role = 'librarian'", OTHER_ID)
    api.headers.update(staff)
    return api


def today() -> date:
    return datetime.now(PHILIPPINE_TIME).date()


def act(client: TestClient, action: str, record_id: int = 1, **body):
    return client.post(f"/borrow-requests/{record_id}/{action}", json=body or None)


def walk_in(client: TestClient, book_id: int = 1, student_id: str = STUDENT_ID, **body):
    return client.post("/walk-ins", json={"student_id": student_id, "book_id": book_id, **body})


def find(client: TestClient, student_id: str = STUDENT_ID):
    return client.post("/students/find", json={"student_id": student_id})


def due_day(record: dict) -> date:
    due = datetime.fromisoformat(record["due_at"]).astimezone(PHILIPPINE_TIME)
    assert (due.hour, due.minute, due.second) == (23, 59, 59)
    return due.date()


# Who may use the staff endpoints


@pytest.mark.parametrize(("method", "path", "body"), STAFF_ENDPOINTS)
@pytest.mark.parametrize(
    ("headers", "status_code"),
    [({}, 401), (bearer("not-a-token"), 401), (STUDENT, 403)],
    ids=["no-token", "bad-token", "student"],
)
def test_others_are_refused(
    desk: TestClient,
    database: Engine,
    method: str,
    path: str,
    body: dict | None,
    headers: dict[str, str],
    status_code: int,
) -> None:
    sample(database, 1)
    desk.headers.pop("Authorization")

    response = desk.request(method, path, json=body, headers=headers)

    assert response.status_code == status_code
    assert statuses(database) == ["Requested"]


@pytest.mark.parametrize(("method", "path", "body"), STAFF_ENDPOINTS)
def test_staff_who_are_turned_off_are_refused(
    desk: TestClient, database: Engine, method: str, path: str, body: dict | None
) -> None:
    sample(database, 1)
    change(database, "is_active = false", OTHER_ID)

    assert desk.request(method, path, json=body).status_code == 403
    assert statuses(database) == ["Requested"]


def test_an_admin_can_look_at_the_records(desk: TestClient, database: Engine) -> None:
    change(database, "role = 'admin'", OTHER_ID)
    sample(database, 1)

    assert desk.get("/borrow-requests").json()["total"] == 1


@pytest.mark.parametrize(("method", "path", "body"), STAFF_ENDPOINTS[1:])
def test_an_admin_cannot_change_records(
    desk: TestClient, database: Engine, method: str, path: str, body: dict | None
) -> None:
    change(database, "role = 'admin'", OTHER_ID)
    sample(database, 1)

    response = desk.request(method, path, json=body)

    assert response.status_code == 403
    assert response.json() == {"detail": "Not allowed"}
    assert statuses(database) == ["Requested"]


# The staff list


def test_the_list_is_oldest_first_by_status(desk: TestClient, database: Engine) -> None:
    for book_id, status in [(1, "Requested"), (2, "Ready for pickup"), (3, "Requested")]:
        sample(database, book_id, status=status)

    waiting = desk.get("/borrow-requests").json()
    assert [item["book"]["id"] for item in waiting["items"]] == [1, 3]
    assert waiting["total"] == 2
    assert waiting["items"][0]["student"] == {"name": "Private Name", "student_id": STUDENT_ID}
    assert "dnsc.edu.ph" not in desk.get("/borrow-requests").text

    ready = desk.get("/borrow-requests", params={"status": "Ready for pickup"}).json()
    assert [item["book"]["id"] for item in ready["items"]] == [2]
    assert desk.get("/borrow-requests", params={"status": "Borrowed"}).json()["total"] == 0
    second = desk.get("/borrow-requests", params={"page": 2, "page_size": 1}).json()
    assert [item["book"]["id"] for item in second["items"]] == [3]


@pytest.mark.parametrize("params", [{"status": "Cancelled"}, {"page": 0}, {"page_size": 101}])
def test_wrong_list_input_is_refused(desk: TestClient, params: dict) -> None:
    assert desk.get("/borrow-requests", params=params).status_code == 422


# Mark ready and reject


def test_mark_ready_once(desk: TestClient, database: Engine) -> None:
    sample(database, 1)

    response = act(desk, "ready")

    assert response.status_code == 200
    assert response.json()["status"] == "Ready for pickup"
    assert response.json()["ready_at"] is not None
    again = act(desk, "ready")
    assert again.status_code == 409
    assert again.json() == {"detail": "Only a requested record can be marked ready"}


@pytest.mark.parametrize("status", [s for s in Status if s != Status.REQUESTED])
def test_only_a_requested_record_can_be_marked_ready(
    desk: TestClient, database: Engine, status: Status
) -> None:
    sample(database, 1, status=status)

    assert act(desk, "ready").status_code == 409
    assert statuses(database) == [status]


@pytest.mark.parametrize("status", ["Requested", "Ready for pickup"])
def test_reject_with_a_reason_frees_the_copy(
    desk: TestClient, database: Engine, status: str
) -> None:
    sample(database, 1, status=status)

    response = act(desk, "reject", reason="  The   copy is damaged ")

    assert response.status_code == 200
    assert response.json()["status"] == "Rejected"
    assert response.json()["reason"] == "The copy is damaged"
    assert desk.get("/books/1").json()["copies_available"] == 5
    assert mine(desk, STUDENT)["items"][0]["reason"] == "The copy is damaged"


@pytest.mark.parametrize("status", ["Borrowed", "Returned", "Cancelled", "Rejected", "Voided"])
def test_other_records_cannot_be_rejected(
    desk: TestClient, database: Engine, status: str
) -> None:
    sample(database, 1, status=status)

    response = act(desk, "reject", reason="No")

    assert response.status_code == 409
    assert response.json() == {"detail": "This record cannot be rejected"}


@pytest.mark.parametrize(
    "body", [{}, {"reason": "   "}, {"reason": "x" * 301}, {"reason": "No", "status": "Borrowed"}]
)
def test_a_reason_is_needed(desk: TestClient, database: Engine, body: dict) -> None:
    sample(database, 1)

    assert desk.post("/borrow-requests/1/reject", json=body).status_code == 422
    assert statuses(database) == ["Requested"]


@pytest.mark.parametrize("action", ["ready", "reject", "handover", "return"])
def test_an_unknown_record_is_not_found(desk: TestClient, action: str) -> None:
    body = {"reason": "No"} if action == "reject" else {}

    response = act(desk, action, 99, **body)

    assert response.status_code == 404
    assert response.json() == {"detail": "Borrow record not found"}


# Handover and the due date


@pytest.mark.parametrize("status", ["Requested", "Ready for pickup"])
def test_hand_over_sets_the_due_date(desk: TestClient, database: Engine, status: str) -> None:
    sample(database, 1, status=status)

    response = act(desk, "handover")

    assert response.status_code == 200
    record = response.json()
    assert record["status"] == "Borrowed"
    assert record["borrowed_at"] is not None
    assert record["ready_at"] is None
    assert due_day(record) == today() + timedelta(days=7)
    assert desk.get("/books/1").json()["copies_available"] == 4
    assert mine(desk, STUDENT)["items"][0]["status"] == "Borrowed"


def test_the_usual_number_of_days_is_a_setting(
    desk: TestClient, database: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "borrow_days", 3)
    sample(database, 1)

    assert due_day(act(desk, "handover").json()) == today() + timedelta(days=3)


@pytest.mark.parametrize("days", [0, 30])
def test_staff_may_choose_the_due_date(desk: TestClient, database: Engine, days: int) -> None:
    sample(database, 1)
    chosen = today() + timedelta(days=days)

    response = act(desk, "handover", due_date=chosen.isoformat())

    assert due_day(response.json()) == chosen


@pytest.mark.parametrize("days", [-1, 31])
def test_a_due_date_outside_the_limits_is_refused(
    desk: TestClient, database: Engine, days: int
) -> None:
    sample(database, 1)

    response = act(desk, "handover", due_date=(today() + timedelta(days=days)).isoformat())

    assert response.status_code == 409
    assert response.json() == {"detail": "The due date must be from today to 30 days from today"}
    assert statuses(database) == ["Requested"]


@pytest.mark.parametrize(
    ("now", "usual_day"),
    [
        (datetime(2026, 12, 5, 15, 59, 59, tzinfo=UTC), date(2026, 12, 12)),
        (datetime(2026, 12, 5, 16, 0, 0, tzinfo=UTC), date(2026, 12, 13)),
    ],
    ids=["before-midnight", "after-midnight"],
)
def test_days_are_counted_in_the_philippines(now: datetime, usual_day: date) -> None:
    due = due_moment(None, 7, now)

    assert due == datetime(usual_day.year, usual_day.month, usual_day.day, 23, 59, 59,
                           tzinfo=PHILIPPINE_TIME)
    with pytest.raises(staff_borrowing.BadDueDateError):
        due_moment(usual_day - timedelta(days=8), 7, now)


@pytest.mark.parametrize("status", ["Borrowed", "Returned", "Cancelled", "Rejected", "Expired"])
def test_other_records_cannot_be_handed_over(
    desk: TestClient, database: Engine, status: str
) -> None:
    sample(database, 1, status=status)

    response = act(desk, "handover")

    assert response.status_code == 409
    assert response.json() == {"detail": "This record cannot be handed over"}


@pytest.mark.parametrize("change_to", ["is_active = false", "role = 'librarian'"])
def test_no_hand_over_to_an_account_that_is_not_an_active_student(
    desk: TestClient, database: Engine, change_to: str
) -> None:
    sample(database, 1)
    change(database, change_to)

    response = act(desk, "handover")

    assert response.status_code == 409
    assert response.json() == {"detail": "This account is not an active student"}
    assert statuses(database) == ["Requested"]


# Finding a student


def test_find_a_student_with_the_books_they_hold(desk: TestClient, database: Engine) -> None:
    sample(database, 1, status="Borrowed")
    sample(database, 2)
    sample(database, 3, status="Returned")

    response = find(desk, f"  {STUDENT_ID} ")

    assert response.status_code == 200
    found = response.json()
    assert (found["name"], found["student_id"], found["is_active"]) == (
        "Private Name",
        STUDENT_ID,
        True,
    )
    assert [item["book"]["id"] for item in found["records"]] == [1, 2]
    assert "dnsc.edu.ph" not in response.text


def test_an_account_that_is_turned_off_is_shown_so(desk: TestClient, database: Engine) -> None:
    change(database, "is_active = false")

    assert find(desk).json()["is_active"] is False


@pytest.mark.parametrize("change_to", ["student_id = '2023-77777'", "role = 'librarian'"])
def test_no_student_with_this_id(desk: TestClient, database: Engine, change_to: str) -> None:
    change(database, change_to)

    for response in (find(desk), walk_in(desk)):
        assert response.status_code == 404
        assert response.json() == {"detail": "No student with this student ID"}
    assert statuses(database) == []


def test_a_student_id_is_never_in_an_address_or_a_log(
    desk: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.DEBUG, logger="app"):
        find(desk)
        walk_in(desk)

    assert STUDENT_ID not in caplog.text
    for path, operations in desk.get("/openapi.json").json()["paths"].items():
        assert "student_id" not in path
        for operation in operations.values():
            assert "student_id" not in [p["name"] for p in operation.get("parameters", [])]
    wrong = find(desk, "abc-private")
    assert wrong.status_code == 422
    assert "abc-private" not in wrong.text


# Walk-ins


def test_a_walk_in_makes_a_borrowed_record(desk: TestClient, database: Engine) -> None:
    response = walk_in(desk, 2, due_date=(today() + timedelta(days=2)).isoformat())

    assert response.status_code == 201
    record = response.json()
    assert record["status"] == "Borrowed"
    assert record["requested_at"] is None
    assert record["ready_at"] is None
    assert record["student"]["student_id"] == STUDENT_ID
    assert due_day(record) == today() + timedelta(days=2)
    assert desk.get("/books/2").json()["copies_available"] == 4


@pytest.mark.parametrize("status", ["Requested", "Ready for pickup"])
def test_a_walk_in_hands_over_a_waiting_request(
    desk: TestClient, database: Engine, status: str
) -> None:
    for book_id in (2, 3):
        sample(database, book_id)
    sample(database, 1, status=status)

    response = walk_in(desk, 1)

    # Even with 3 books held, because no new record is made.
    assert response.status_code == 200
    assert response.json()["id"] == 3
    assert statuses(database) == ["Requested", "Requested", "Borrowed"]


def test_a_walk_in_after_a_finished_record_makes_a_new_one(
    desk: TestClient, database: Engine
) -> None:
    sample(database, 1, status="Returned")

    assert walk_in(desk, 1).status_code == 201
    assert statuses(database) == ["Returned", "Borrowed"]


def test_walk_in_refusals(desk: TestClient, database: Engine) -> None:
    def refused(response, status_code: int, detail: str) -> None:
        assert (response.status_code, response.json()) == (status_code, {"detail": detail})

    with database.begin() as connection:
        connection.execute(text("UPDATE public.books SET is_retired = true WHERE id = 5"))
    refused(walk_in(desk, 5), 404, "Book not found")
    refused(walk_in(desk, 99), 404, "Book not found")
    for number in range(101, 106):
        sample(database, 4, make_extra_student(desk, database, number), "Borrowed")
    refused(walk_in(desk, 4), 409, "No copy of this book is left")
    sample(database, 1, status="Borrowed")
    refused(walk_in(desk, 1), 409, "The student already has this book")
    sample(database, 2, status="Borrowed")
    sample(database, 3)
    refused(walk_in(desk, 4), 409, "The student already has 3 books")
    change(database, "is_active = false")
    refused(walk_in(desk, 4), 409, "This account is not an active student")
    assert len(statuses(database)) == 8


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"student_id": STUDENT_ID},
        {"book_id": 1},
        {"student_id": STUDENT_ID, "book_id": 1, "due_date": "next week"},
        {"student_id": STUDENT_ID, "book_id": 1, "status": "Returned"},
    ],
)
def test_wrong_walk_in_input_is_refused(desk: TestClient, database: Engine, body: dict) -> None:
    assert desk.post("/walk-ins", json=body).status_code == 422
    assert statuses(database) == []


# Returns


def test_a_return_frees_the_copy(desk: TestClient, database: Engine) -> None:
    handed = walk_in(desk, 1).json()

    response = act(desk, "return")

    assert response.status_code == 200
    record = response.json()
    assert record["status"] == "Returned"
    assert record["returned_at"] is not None
    assert (record["borrowed_at"], record["due_at"]) == (handed["borrowed_at"], handed["due_at"])
    assert record["student"]["student_id"] == STUDENT_ID
    assert desk.get("/books/1").json()["copies_available"] == 5
    assert find(desk).json()["records"] == []
    assert mine(desk, STUDENT)["items"][0]["status"] == "Returned"
    assert mine(desk, STUDENT)["items"][0]["returned_at"] == record["returned_at"]


def test_a_return_cannot_happen_twice(desk: TestClient, database: Engine) -> None:
    sample(database, 1, status="Borrowed")
    first = act(desk, "return").json()

    again = act(desk, "return")

    assert again.status_code == 409
    assert again.json() == {"detail": "Only a borrowed record can be returned"}
    returned = desk.get("/borrow-requests", params={"status": "Returned"}).json()
    assert returned["items"][0]["returned_at"] == first["returned_at"]


@pytest.mark.parametrize("status", [s for s in Status if s != Status.BORROWED])
def test_only_a_borrowed_record_can_be_returned(
    desk: TestClient, database: Engine, status: Status
) -> None:
    sample(database, 1, status=status)

    response = act(desk, "return")

    assert response.status_code == 409
    assert response.json() == {"detail": "Only a borrowed record can be returned"}
    assert statuses(database) == [status]


def test_a_late_book_can_be_returned(desk: TestClient, database: Engine) -> None:
    sample(database, 1, status="Borrowed")
    with database.begin() as connection:
        connection.execute(
            text("UPDATE public.transactions SET due_at = now() - interval '30 days'")
        )

    assert act(desk, "return").status_code == 200


@pytest.mark.parametrize("change_to", ["is_active = false", "role = 'librarian'"])
def test_a_return_does_not_depend_on_the_account(
    desk: TestClient, database: Engine, change_to: str
) -> None:
    sample(database, 1, status="Borrowed")
    change(database, change_to)

    assert act(desk, "return").status_code == 200


def test_a_retired_book_can_be_returned(desk: TestClient, database: Engine) -> None:
    sample(database, 1, status="Borrowed")
    with database.begin() as connection:
        connection.execute(text("UPDATE public.books SET is_retired = true WHERE id = 1"))

    assert act(desk, "return").status_code == 200
    assert desk.get("/books/1").json()["copies_available"] == 0


def test_a_return_makes_room_for_the_student(desk: TestClient, database: Engine) -> None:
    for book_id in (1, 2, 3):
        sample(database, book_id, status="Borrowed")
    assert walk_in(desk, 4).status_code == 409

    assert act(desk, "return").status_code == 200

    # The same title again, now that only 2 books are held.
    assert walk_in(desk, 1).status_code == 201


def test_returned_records_are_listed_newest_return_first(
    desk: TestClient, database: Engine
) -> None:
    for book_id in (1, 2, 3):
        sample(database, book_id, status="Borrowed")
    for record_id in (2, 3, 1):
        assert act(desk, "return", record_id).status_code == 200

    returned = desk.get("/borrow-requests", params={"status": "Returned"}).json()

    assert [item["id"] for item in returned["items"]] == [1, 3, 2]
    assert returned["total"] == 3
    second = desk.get(
        "/borrow-requests", params={"status": "Returned", "page": 2, "page_size": 1}
    ).json()
    assert [item["id"] for item in second["items"]] == [3]


# Actions at the same moment


def test_two_staff_marking_one_record_ready(desk: TestClient, database: Engine) -> None:
    sample(database, 1)

    def ready(db: Session) -> None:
        try:
            staff_borrowing.mark_ready(db, 1)
        except staff_borrowing.NotRequestedError:
            raise borrowing.LimitReachedError from None  # A name `at_once` reports.

    assert at_once(database, [ready, ready]) == ["LimitReachedError", "ok"]


def lock_record_row() -> str:
    return "SELECT id FROM public.transactions WHERE id = 1 FOR UPDATE"


def set_status(status: str):
    return lambda connection: connection.execute(
        text("UPDATE public.transactions SET status = :status WHERE id = 1"), {"status": status}
    )


@pytest.mark.parametrize(
    ("other_action", "job", "error"),
    [
        (
            "Returned",
            lambda db: staff_borrowing.take_back(db, 1),
            staff_borrowing.NotBorrowedError,
        ),
        (
            "Ready for pickup",
            lambda db: staff_borrowing.mark_ready(db, 1),
            staff_borrowing.NotRequestedError,
        ),
        (
            "Cancelled",
            lambda db: staff_borrowing.reject(db, 1, "No"),
            staff_borrowing.CannotRejectError,
        ),
        (
            "Cancelled",
            lambda db: staff_borrowing.hand_over(db, 1, None, 7),
            staff_borrowing.CannotHandOverError,
        ),
        (
            "Rejected",
            lambda db: staff_borrowing.hand_over(db, 1, None, 7),
            staff_borrowing.CannotHandOverError,
        ),
    ],
    ids=["two-returns", "two-ready", "cancel-then-reject", "cancel-then-handover", "reject-then-handover"],
)
def test_a_record_is_read_again_after_waiting(
    desk: TestClient, database: Engine, other_action: str, job, error: type[Exception]
) -> None:
    # A return starts from a book that is out; the others from a waiting request.
    sample(database, 1, status="Borrowed" if other_action == "Returned" else "Requested")

    with pytest.raises(error):
        while_locked(database, lock_record_row(), set_status(other_action), job)

    assert statuses(database) == [other_action]


def test_a_retire_waiting_on_a_handover_leaves_it_borrowed(
    desk: TestClient, database: Engine
) -> None:
    sample(database, 1)

    while_locked(
        database,
        "SELECT id FROM public.books WHERE id = 1 FOR UPDATE",
        set_status("Borrowed"),
        lambda db: books.set_retired(db, 1, True),
    )

    assert statuses(database) == ["Borrowed"]


def test_a_handover_waiting_on_a_retire_is_refused(desk: TestClient, database: Engine) -> None:
    sample(database, 1)

    def retire(connection) -> None:
        connection.execute(text("UPDATE public.books SET is_retired = true WHERE id = 1"))
        set_status("Rejected")(connection)

    with pytest.raises(staff_borrowing.CannotHandOverError):
        while_locked(
            database,
            "SELECT id FROM public.books WHERE id = 1 FOR UPDATE",
            retire,
            lambda db: staff_borrowing.hand_over(db, 1, None, 7),
        )


def lock_student_row() -> str:
    return f"SELECT id FROM public.profiles WHERE id = '{USER_ID}' FOR UPDATE"


def at_the_desk(book_id: int):
    return lambda db: staff_borrowing.walk_in(db, STUDENT_ID, book_id, None, 7)


def test_a_walk_in_counts_after_waiting_for_the_student(
    desk: TestClient, database: Engine
) -> None:
    sample(database, 1)
    sample(database, 2)

    with pytest.raises(borrowing.LimitReachedError):
        while_locked(
            database,
            lock_student_row(),
            lambda connection: add_record(connection, 3),
            at_the_desk(4),
        )


def test_a_walk_in_counts_after_waiting_for_the_book(
    desk: TestClient, database: Engine
) -> None:
    users = [make_extra_student(desk, database, number) for number in range(101, 106)]
    for user_id in users[:4]:
        sample(database, 1, user_id)

    with pytest.raises(borrowing.NoCopyLeftError):
        while_locked(
            database,
            "SELECT id FROM public.books WHERE id = 1 FOR UPDATE",
            lambda connection: add_record(connection, 1, users[4]),
            at_the_desk(1),
        )


def test_a_walk_in_sees_an_account_turned_off_while_waiting(
    desk: TestClient, database: Engine
) -> None:
    with pytest.raises(staff_borrowing.InactiveStudentError):
        while_locked(
            database,
            lock_student_row(),
            lambda connection: connection.execute(
                text("UPDATE public.profiles SET is_active = false WHERE id = :id"),
                {"id": uuid.UUID(USER_ID)},
            ),
            at_the_desk(1),
        )
    assert statuses(database) == []
