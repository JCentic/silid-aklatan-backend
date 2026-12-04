"""Borrow request tests. They use the local test database and throwaway tokens."""

import time
import uuid
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Connection, Engine, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.transaction import HOLDING, Status
from app.services import books, borrowing
from tests.test_auth import USER_ID, bearer
from tests.test_profiles import OTHER_EMAIL, OTHER_ID, api, change, signed_in  # noqa: F401

FREED = [status for status in Status if status not in HOLDING]
BORROW_ENDPOINTS = [
    ("POST", "/borrow-requests"),
    ("POST", "/borrow-requests/1/cancel"),
    ("GET", "/me/borrowings"),
]


def add_books(database: Engine, count: int) -> None:
    """Books with the IDs 1 to `count`."""
    with database.begin() as connection:
        for number in range(1, count + 1):
            connection.execute(
                text(
                    "INSERT INTO public.books (title, author, subject)"
                    " VALUES (:title, 'Ana Cruz', 'Mathematics')"
                ),
                {"title": f"Book {number}"},
            )


def make_student(
    api: TestClient, database: Engine, user_id: str, email: str, number: int  # noqa: F811
) -> dict[str, str]:
    """A student with a saved student ID. Returns their sign-in header."""
    headers = signed_in(user_id, email)
    assert api.get("/me", headers=headers).status_code == 200
    change(database, f"student_id = '2023-{number:05d}'", user_id)
    return headers


def make_extra_student(api: TestClient, database: Engine, number: int) -> str:  # noqa: F811
    user_id = str(uuid.UUID(int=number))
    make_student(api, database, user_id, f"student{number}@dnsc.edu.ph", number)
    return user_id


def add_record(
    connection: Connection, book_id: int, user_id: str = USER_ID, status: str = "Requested"
) -> None:
    connection.execute(
        text(
            "INSERT INTO public.transactions (profile_id, book_id, status)"
            " VALUES (:user_id, :book_id, :status)"
        ),
        {"user_id": user_id, "book_id": book_id, "status": str(status)},
    )


def sample(
    database: Engine, book_id: int, user_id: str = USER_ID, status: str = "Requested"
) -> None:
    """A row for a status that no endpoint can set yet."""
    with database.begin() as connection:
        add_record(connection, book_id, user_id, status)


def statuses(database: Engine) -> list[str]:
    with database.connect() as connection:
        return list(
            connection.scalars(text("SELECT status FROM public.transactions ORDER BY id"))
        )


@pytest.fixture
def student(api: TestClient, database: Engine) -> TestClient:  # noqa: F811
    """A client whose requests come from a student, with five books to borrow."""
    add_books(database, 5)
    api.headers.update(make_student(api, database, USER_ID, "private-student@dnsc.edu.ph", 1))
    return api


@pytest.fixture
def other(student: TestClient, database: Engine) -> dict[str, str]:
    return make_student(student, database, OTHER_ID, OTHER_EMAIL, 2)


def request(client: TestClient, book_id: int, headers: dict[str, str] | None = None):
    return client.post("/borrow-requests", json={"book_id": book_id}, headers=headers)


def cancel(client: TestClient, record_id: int, headers: dict[str, str] | None = None):
    return client.post(f"/borrow-requests/{record_id}/cancel", headers=headers)


def mine(client: TestClient, headers: dict[str, str] | None = None, **params: Any):
    response = client.get("/me/borrowings", params=params, headers=headers)
    assert response.status_code == 200
    return response.json()


def left(client: TestClient, book_id: int = 1) -> int:
    return client.get(f"/books/{book_id}").json()["copies_available"]


# Who may use the borrow endpoints


@pytest.mark.parametrize(("method", "path"), BORROW_ENDPOINTS)
@pytest.mark.parametrize(
    ("headers", "status_code"),
    [({}, 401), (bearer("not-a-token"), 401), (signed_in(), 409)],
    ids=["no-token", "bad-token", "no-profile"],
)
def test_callers_without_a_profile_are_refused(
    api: TestClient,  # noqa: F811
    database: Engine,
    method: str,
    path: str,
    headers: dict[str, str],
    status_code: int,
) -> None:
    response = api.request(method, path, json={"book_id": 1}, headers=headers)

    assert response.status_code == status_code


@pytest.mark.parametrize(("method", "path"), BORROW_ENDPOINTS)
@pytest.mark.parametrize("change_to", ["role = 'librarian'", "role = 'admin'", "is_active = false"])
def test_staff_and_inactive_accounts_are_refused(
    student: TestClient, database: Engine, method: str, path: str, change_to: str
) -> None:
    sample(database, 1)
    change(database, change_to)

    response = student.request(method, path, json={"book_id": 2})

    assert response.status_code == 403
    assert statuses(database) == ["Requested"]


# Request a book


def test_a_student_requests_a_book(student: TestClient) -> None:
    response = request(student, 1)

    assert response.status_code == 201
    record = response.json()
    assert record["status"] == "Requested"
    assert record["book"] == {"id": 1, "title": "Book 1", "author": "Ana Cruz", "cover_id": None}
    assert record["requested_at"] is not None
    assert record["created_at"] is not None
    for name in ("ready_at", "borrowed_at", "due_at", "returned_at", "reason"):
        assert record[name] is None
    assert left(student) == 4


def test_a_student_id_is_needed(student: TestClient, database: Engine) -> None:
    change(database, "student_id = NULL")

    response = request(student, 1)

    assert response.status_code == 409
    assert response.json() == {"detail": "Save your student ID first"}
    assert statuses(database) == []
    # Cancelling and reading do not need one.
    assert mine(student)["total"] == 0


@pytest.mark.parametrize(
    "body",
    [{}, {"book_id": 0}, {"book_id": "one"}, {"book_id": 1, "profile_id": OTHER_ID}],
)
def test_wrong_input_is_refused(student: TestClient, database: Engine, body: dict) -> None:
    assert student.post("/borrow-requests", json=body).status_code == 422
    assert statuses(database) == []


@pytest.mark.parametrize("book_id", [4, 99])
def test_a_retired_or_unknown_book_is_not_found(
    student: TestClient, database: Engine, book_id: int
) -> None:
    with database.begin() as connection:
        connection.execute(text("UPDATE public.books SET is_retired = true WHERE id = 4"))

    response = request(student, book_id)

    assert response.status_code == 404
    assert response.json() == {"detail": "Book not found"}
    assert statuses(database) == []


@pytest.mark.parametrize("held", HOLDING)
def test_only_one_copy_of_a_title(student: TestClient, database: Engine, held: Status) -> None:
    sample(database, 1, status=held)

    response = request(student, 1)

    assert response.status_code == 409
    assert response.json() == {"detail": "You already have this book"}


def test_at_most_three_books(student: TestClient, database: Engine) -> None:
    for book_id, held in enumerate(HOLDING, start=1):
        sample(database, book_id, status=held)

    response = request(student, 4)

    assert response.status_code == 409
    assert response.json() == {"detail": "You can have at most 3 books at a time"}
    # Holding the title is reported before the limit.
    assert request(student, 1).json() == {"detail": "You already have this book"}


@pytest.mark.parametrize("freed", FREED)
def test_a_finished_record_frees_the_limit_and_the_copy(
    student: TestClient, database: Engine, freed: Status
) -> None:
    for book_id in (1, 2, 3):
        sample(database, book_id, status=freed)

    assert left(student) == 5
    assert request(student, 1).status_code == 201


def test_a_title_with_no_copy_left_is_refused(student: TestClient, database: Engine) -> None:
    for number, held in zip(range(101, 106), [*HOLDING, *HOLDING], strict=False):
        sample(database, 1, make_extra_student(student, database, number), held)

    response = request(student, 1)

    assert response.status_code == 409
    assert response.json() == {"detail": "No copy of this book is left"}
    assert left(student) == 0


def test_the_database_refuses_a_second_holding_record(
    student: TestClient, database: Engine
) -> None:
    sample(database, 1)

    with pytest.raises(IntegrityError, match="uq_transactions_holding"):
        sample(database, 1, status="Borrowed")


def test_the_database_refuses_an_unknown_status(student: TestClient, database: Engine) -> None:
    with pytest.raises(IntegrityError, match="ck_transactions_status"):
        sample(database, 1, status="Lost")


@pytest.mark.parametrize("table", ["books", "profiles"])
def test_a_book_or_student_with_records_cannot_be_deleted(
    student: TestClient, database: Engine, table: str
) -> None:
    sample(database, 1)

    with pytest.raises(IntegrityError), database.begin() as connection:
        connection.execute(text(f"DELETE FROM public.{table}"))


def test_the_table_has_row_level_security(database: Engine) -> None:
    with database.connect() as connection:
        assert connection.scalar(
            text("SELECT relrowsecurity FROM pg_class WHERE oid = 'public.transactions'::regclass")
        )


# Cancel


@pytest.mark.parametrize("waiting", ["Requested", "Ready for pickup"])
def test_a_waiting_record_can_be_cancelled_twice(
    student: TestClient, database: Engine, waiting: str
) -> None:
    sample(database, 1, status=waiting)

    for _ in range(2):
        response = cancel(student, 1)
        assert response.status_code == 200
        assert response.json()["status"] == "Cancelled"
    assert left(student) == 5
    assert request(student, 1).status_code == 201


@pytest.mark.parametrize("past", ["Borrowed", "Returned", "Rejected", "Expired", "Voided"])
def test_other_records_cannot_be_cancelled(
    student: TestClient, database: Engine, past: str
) -> None:
    sample(database, 1, status=past)

    response = cancel(student, 1)

    assert response.status_code == 409
    assert response.json() == {"detail": "This record cannot be cancelled"}
    assert statuses(database) == [past]


def test_a_student_cannot_cancel_another_students_record(
    student: TestClient, database: Engine, other: dict[str, str]
) -> None:
    request(student, 1)

    for record_id, headers in ((1, other), (99, None)):
        response = cancel(student, record_id, headers)
        assert response.status_code == 404
        assert response.json() == {"detail": "Borrow record not found"}
    assert statuses(database) == ["Requested"]


# My Borrowings


def test_a_student_sees_only_their_own_records_newest_first(
    student: TestClient, other: dict[str, str]
) -> None:
    request(student, 1)
    request(student, 2)
    request(student, 3, other)
    cancel(student, 1)

    everything = mine(student)
    assert [item["book"]["id"] for item in everything["items"]] == [2, 1]
    assert everything["total"] == 2
    assert [item["book"]["id"] for item in mine(student, active=True)["items"]] == [2]
    assert [item["book"]["id"] for item in mine(student, other)["items"]] == [3]

    second = mine(student, page=2, page_size=1)
    assert (second["total"], second["page"], second["page_size"]) == (2, 2, 1)
    assert [item["book"]["id"] for item in second["items"]] == [1]


def test_a_record_of_a_retired_book_is_still_shown(
    student: TestClient, database: Engine
) -> None:
    sample(database, 1, status="Returned")
    with database.begin() as connection:
        connection.execute(text("UPDATE public.books SET is_retired = true"))

    assert mine(student)["items"][0]["book"]["title"] == "Book 1"


@pytest.mark.parametrize("params", [{"page": 0}, {"page_size": 101}, {"active": "maybe"}])
def test_wrong_list_input_is_refused(student: TestClient, params: dict) -> None:
    assert student.get("/me/borrowings", params=params).status_code == 422


# Copies left in the catalog


def test_search_shows_and_filters_by_copies_left(student: TestClient, database: Engine) -> None:
    for number in range(101, 106):
        sample(database, 1, make_extra_student(student, database, number))
    request(student, 2)

    everything = student.get("/books").json()
    assert [book["copies_available"] for book in everything["items"]] == [0, 4, 5, 5, 5]
    available = student.get("/books", params={"available_only": True}).json()
    assert [book["id"] for book in available["items"]] == [2, 3, 4, 5]
    assert available["total"] == 4


# Retiring a book


def test_retiring_rejects_only_the_waiting_records_of_that_book(
    student: TestClient, database: Engine
) -> None:
    for number, status in zip(range(101, 105), [*HOLDING, Status.RETURNED], strict=True):
        sample(database, 1, make_extra_student(student, database, number), status)
    sample(database, 2)

    with Session(database) as db:
        books.set_retired(db, 1, True)

    after = ["Rejected", "Rejected", "Borrowed", "Returned", "Requested"]
    assert statuses(database) == after
    rejected = mine(student, signed_in(str(uuid.UUID(int=101)), "student101@dnsc.edu.ph"))
    assert rejected["items"][0]["reason"] == "Book retired"

    with Session(database) as db:
        books.set_retired(db, 1, False)
    assert statuses(database) == after


def test_staff_retiring_through_the_api_rejects_the_request(
    student: TestClient, database: Engine, other: dict[str, str]
) -> None:
    request(student, 1)
    change(database, "role = 'librarian'", OTHER_ID)

    response = student.post("/books/1/retire", headers=other)

    assert response.status_code == 200
    assert response.json()["copies_available"] == 0
    assert statuses(database) == ["Rejected"]


# Requests at the same moment, each on its own database connection


def at_once(database: Engine, jobs: list[Callable[[Session], Any]]) -> list[str]:
    """Start the jobs together. Returns "ok" or the name of the refusal for each."""
    start = Barrier(len(jobs))

    def run(job: Callable[[Session], Any]) -> str:
        with Session(database) as db:
            db.connection()  # Connect first, so the jobs really overlap.
            start.wait(timeout=10)
            try:
                job(db)
            except (borrowing.NoCopyLeftError, borrowing.LimitReachedError) as error:
                return type(error).__name__
            return "ok"

    with ThreadPoolExecutor(max_workers=len(jobs)) as pool:
        return sorted(pool.map(run, jobs))


def asks(user_id: str, book_id: int) -> Callable[[Session], Any]:
    return lambda db: borrowing.request_book(db, uuid.UUID(user_id), book_id)


def test_two_students_asking_for_the_last_copy(
    student: TestClient, database: Engine, other: dict[str, str]
) -> None:
    for number in range(101, 105):
        sample(database, 1, make_extra_student(student, database, number))

    results = at_once(database, [asks(USER_ID, 1), asks(OTHER_ID, 1)])

    assert results == ["NoCopyLeftError", "ok"]
    assert len(statuses(database)) == 5


def test_one_student_asking_for_two_books_with_two_already(
    student: TestClient, database: Engine
) -> None:
    sample(database, 1)
    sample(database, 2)

    results = at_once(database, [asks(USER_ID, 3), asks(USER_ID, 4)])

    assert results == ["LimitReachedError", "ok"]
    assert len(statuses(database)) == 3


def while_locked(
    database: Engine, lock: str, change_rows: Callable[[Connection], None], job: Callable
) -> Any:
    """Run `job` while another connection holds a lock and changes rows.

    The job must wait, and must then see the change. This does not depend on luck.
    """
    with ThreadPoolExecutor(max_workers=1) as pool, Session(database) as db:
        with database.begin() as connection:
            connection.execute(text(lock))
            change_rows(connection)
            waiting = pool.submit(job, db)
            time.sleep(0.5)
            assert not waiting.done(), "the job did not wait for the lock"
        return waiting.result(timeout=10)


def test_the_last_copy_is_counted_after_waiting_for_the_book(
    student: TestClient, database: Engine
) -> None:
    users = [make_extra_student(student, database, number) for number in range(101, 106)]
    for user_id in users[:4]:
        sample(database, 1, user_id)

    with pytest.raises(borrowing.NoCopyLeftError):
        while_locked(
            database,
            "SELECT id FROM public.books WHERE id = 1 FOR UPDATE",
            lambda connection: add_record(connection, 1, users[4]),
            asks(USER_ID, 1),
        )


def test_the_limit_is_counted_after_waiting_for_the_student(
    student: TestClient, database: Engine
) -> None:
    sample(database, 1)
    sample(database, 2)

    with pytest.raises(borrowing.LimitReachedError):
        while_locked(
            database,
            f"SELECT id FROM public.profiles WHERE id = '{USER_ID}' FOR UPDATE",
            lambda connection: add_record(connection, 3),
            asks(USER_ID, 4),
        )


def test_a_request_waiting_on_a_retire_finds_no_book(
    student: TestClient, database: Engine
) -> None:
    with pytest.raises(books.BookNotFoundError):
        while_locked(
            database,
            "SELECT id FROM public.books WHERE id = 1 FOR UPDATE",
            lambda connection: connection.execute(
                text("UPDATE public.books SET is_retired = true WHERE id = 1")
            ),
            asks(USER_ID, 1),
        )
    assert statuses(database) == []


def test_a_retire_waiting_on_a_request_rejects_it(student: TestClient, database: Engine) -> None:
    while_locked(
        database,
        "SELECT id FROM public.books WHERE id = 1 FOR UPDATE",
        lambda connection: add_record(connection, 1),
        lambda db: books.set_retired(db, 1, True),
    )

    assert statuses(database) == ["Rejected"]


def test_a_cancel_waiting_on_a_retire_cannot_undo_it(
    student: TestClient, database: Engine
) -> None:
    sample(database, 1)

    with pytest.raises(borrowing.CannotCancelError):
        while_locked(
            database,
            "SELECT id FROM public.transactions WHERE id = 1 FOR UPDATE",
            lambda connection: connection.execute(
                text("UPDATE public.transactions SET status = 'Rejected' WHERE id = 1")
            ),
            lambda db: borrowing.cancel_request(db, uuid.UUID(USER_ID), 1),
        )
    assert statuses(database) == ["Rejected"]
