"""Catalog tests. They use the local test database and throwaway tokens."""

from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session

from app.models.book import Book, Subject
from app.services import books
from tests.test_profiles import api, change, run_together, signed_in  # noqa: F401

SUBJECT = Subject.COMPUTING.value
NEW_BOOK = {"title": "Clean Code", "author": "Robert C. Martin", "subject": SUBJECT}

# The endpoints that change the catalog. Reading is tested in test_book_search.py.
WRITE_ENDPOINTS = [
    ("POST", "/books"),
    ("PATCH", "/books/1"),
    ("POST", "/books/1/retire"),
    ("POST", "/books/1/restore"),
]


def make_role(api: TestClient, database: Engine, role: str) -> None:
    api.get("/me", headers=signed_in())
    change(database, f"role = '{role}'")


@pytest.fixture
def staff(api: TestClient, database: Engine) -> TestClient:  # noqa: F811
    """A client whose requests come from a librarian."""
    make_role(api, database, "librarian")
    api.headers.update(signed_in())
    return api


def add(staff: TestClient, **changes: Any):
    return staff.post("/books", json={**NEW_BOOK, **changes})


def count_books(database: Engine) -> int:
    with database.connect() as connection:
        return connection.scalar(text("SELECT count(*) FROM public.books"))


# Who may use the catalog


def test_a_librarian_can_use_every_endpoint(
    api: TestClient, database: Engine  # noqa: F811
) -> None:
    make_role(api, database, "librarian")
    headers = signed_in()

    assert api.post("/books", json=NEW_BOOK, headers=headers).status_code == 201
    assert api.get("/books", headers=headers).status_code == 200
    assert api.get("/books/1", headers=headers).status_code == 200
    assert api.patch("/books/1", json={"title": "New"}, headers=headers).status_code == 200
    assert api.post("/books/1/retire", headers=headers).status_code == 200
    assert api.post("/books/1/restore", headers=headers).status_code == 200


@pytest.mark.parametrize(("method", "path"), WRITE_ENDPOINTS)
@pytest.mark.parametrize(
    ("state", "status_code"),
    [
        ("signed-out", 401),
        ("no-profile", 409),
        ("student", 403),
        ("admin", 403),
        ("not-active", 403),
    ],
)
def test_others_are_refused(
    api: TestClient,  # noqa: F811
    database: Engine,
    method: str,
    path: str,
    state: str,
    status_code: int,
) -> None:
    if state in ("student", "admin"):
        make_role(api, database, state)
    if state == "not-active":
        make_role(api, database, "librarian")
        change(database, "is_active = false")
    headers = {} if state == "signed-out" else signed_in()

    response = api.request(method, path, json=NEW_BOOK, headers=headers)

    assert response.status_code == status_code
    assert count_books(database) == 0


# Adding


def test_a_new_book_has_five_copies_and_clean_text(staff: TestClient) -> None:
    response = add(staff, title="  Clean    Code ", author=" Robert  C. Martin")

    assert response.status_code == 201
    assert response.json() == {
        "id": 1,
        **NEW_BOOK,
        "copies_total": 5,
        "copies_available": 5,
        "is_retired": False,
        "ol_work_key": None,
        "cover_id": None,
    }


@pytest.mark.parametrize(
    "changes",
    [
        {"title": ""},
        {"title": "   "},
        {"author": ""},
        {"title": "x" * 301},
        {"title": 5},
        {"subject": "Astrology"},
        {"copies_total": 50},
        {"is_retired": True},
        {"ol_work_key": "/works/OL1W"},
        {"cover_id": 1},
    ],
)
def test_wrong_input_is_refused(
    staff: TestClient, database: Engine, changes: dict[str, Any]
) -> None:
    assert add(staff, **changes).status_code == 422
    assert count_books(database) == 0


def test_longest_title_is_accepted(staff: TestClient) -> None:
    assert add(staff, title="x" * 300).status_code == 201


@pytest.mark.parametrize("retired", [False, True])
def test_the_same_title_and_author_is_refused(
    staff: TestClient, database: Engine, retired: bool
) -> None:
    add(staff)
    if retired:
        staff.post("/books/1/retire")

    response = add(staff, title="  CLEAN   code ", author="robert c. martin")

    assert response.status_code == 409
    assert count_books(database) == 1


def test_the_same_title_by_another_author_is_allowed(staff: TestClient) -> None:
    add(staff)

    assert add(staff, author="Someone Else").status_code == 201


# Reading


def test_the_list_has_pages_and_includes_retired_books(staff: TestClient) -> None:
    for title in ("charlie", "Alpha", "bravo"):
        add(staff, title=title)
    staff.post("/books/1/retire")

    first = staff.get("/books", params={"page_size": 2}).json()
    second = staff.get("/books", params={"page_size": 2, "page": 2}).json()

    assert [book["title"] for book in first["items"]] == ["Alpha", "bravo"]
    assert [book["title"] for book in second["items"]] == ["charlie"]
    assert second["items"][0]["is_retired"] is True
    assert (first["total"], first["page"], first["page_size"]) == (3, 1, 2)


def test_the_default_page_size_is_twenty(staff: TestClient) -> None:
    assert staff.get("/books").json() == {"items": [], "total": 0, "page": 1, "page_size": 20}


@pytest.mark.parametrize("params", [{"page": 0}, {"page_size": 0}, {"page_size": 101}])
def test_wrong_page_numbers_are_refused(staff: TestClient, params: dict[str, int]) -> None:
    assert staff.get("/books", params=params).status_code == 422


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("GET", "/books/99"),
        ("PATCH", "/books/99"),
        ("POST", "/books/99/retire"),
        ("POST", "/books/99/restore"),
    ],
)
def test_an_unknown_book_is_not_found(staff: TestClient, method: str, path: str) -> None:
    response = staff.request(method, path, json={"title": "New"})

    assert response.status_code == 404
    assert response.json() == {"detail": "Book not found"}


def test_a_too_large_id_is_refused(staff: TestClient) -> None:
    assert staff.get("/books/99999999999").status_code == 422


# Editing


def test_editing_changes_only_what_was_sent(staff: TestClient) -> None:
    add(staff)

    response = staff.patch("/books/1", json={"title": "  The   Clean Coder "})

    assert response.status_code == 200
    assert response.json()["title"] == "The Clean Coder"
    assert response.json()["author"] == NEW_BOOK["author"]
    assert staff.get("/books/1").json() == response.json()


def test_a_book_may_change_only_its_capital_letters(staff: TestClient) -> None:
    add(staff)

    assert staff.patch("/books/1", json={"title": "CLEAN CODE"}).status_code == 200


def test_editing_into_another_book_is_refused(staff: TestClient) -> None:
    add(staff)
    add(staff, title="Other")

    response = staff.patch("/books/2", json={"title": "clean code"})

    assert response.status_code == 409
    assert staff.get("/books/2").json()["title"] == "Other"


@pytest.mark.parametrize(
    "body",
    [{}, {"title": None}, {"title": " "}, {"subject": "Astrology"}, {"copies_total": 9}],
)
def test_a_wrong_edit_is_refused(staff: TestClient, body: dict[str, Any]) -> None:
    add(staff)

    assert staff.patch("/books/1", json=body).status_code == 422
    assert staff.get("/books/1").json()["title"] == NEW_BOOK["title"]


# Retiring


def test_retire_and_restore_can_be_repeated(staff: TestClient) -> None:
    add(staff)

    for action, retired in (("retire", True), ("restore", False)):
        for _ in range(2):
            response = staff.post(f"/books/1/{action}")
            assert response.status_code == 200
            assert response.json()["is_retired"] is retired


def test_a_retired_book_can_still_be_edited(staff: TestClient) -> None:
    add(staff)
    staff.post("/books/1/retire")

    response = staff.patch("/books/1", json={"title": "New"})

    assert response.status_code == 200
    assert response.json()["is_retired"] is True


def test_there_is_no_delete(staff: TestClient) -> None:
    add(staff)

    assert staff.delete("/books/1").status_code == 405


# The table


def test_rls_is_on_for_books(database: Engine) -> None:
    with database.connect() as connection:
        assert connection.scalar(
            text("SELECT relrowsecurity FROM pg_class WHERE oid = to_regclass('public.books')")
        )


def test_the_same_book_added_at_once_is_saved_once(database: Engine) -> None:
    def create(db: Session) -> Book | Exception:
        try:
            return books.add_book(db, NEW_BOOK["title"], NEW_BOOK["author"], SUBJECT)
        except books.DuplicateBookError as error:
            return error

    results = run_together(database, [create] * 5)

    assert sum(isinstance(result, books.DuplicateBookError) for result in results) == 4
    assert count_books(database) == 1
