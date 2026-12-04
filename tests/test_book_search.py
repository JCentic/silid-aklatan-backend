"""Search and reading the catalog. They use the local test database."""

from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine

from app.models.book import Subject
from tests.test_books import make_role
from tests.test_profiles import api, change, signed_in  # noqa: F401

COMPUTING = Subject.COMPUTING.value
MATHEMATICS = Subject.MATHEMATICS.value

# ID 4 is retired.
BOOKS = [
    ("Clean Code", "Robert C. Martin", COMPUTING),
    ("Data Structures", "Ana Cruz", COMPUTING),
    ("Linear Algebra", "Martin Reyes", MATHEMATICS),
    ("Old Data Handbook", "Ben Santos", MATHEMATICS),
]
ACTIVE = ["Clean Code", "Data Structures", "Linear Algebra"]
EVERY = [*ACTIVE, "Old Data Handbook"]


@pytest.fixture
def shelf(api: TestClient, database: Engine) -> TestClient:  # noqa: F811
    """A catalog of four books, added by a librarian who is still signed in."""
    make_role(api, database, "librarian")
    api.headers.update(signed_in())
    for title, author, subject in BOOKS:
        api.post("/books", json={"title": title, "author": author, "subject": subject})
    api.post("/books/4/retire")
    return api


@pytest.fixture
def student(shelf: TestClient, database: Engine) -> TestClient:
    change(database, "role = 'student'")
    return shelf


def titles(client: TestClient, **params: Any) -> list[str]:
    response = client.get("/books", params=params)
    assert response.status_code == 200
    page = response.json()
    assert page["total"] == len(page["items"])
    return [book["title"] for book in page["items"]]


# Who may read


@pytest.mark.parametrize("role", ["student", "librarian", "admin"])
def test_every_active_account_can_read(
    shelf: TestClient, database: Engine, role: str
) -> None:
    change(database, f"role = '{role}'")

    assert shelf.get("/books").status_code == 200
    assert shelf.get("/books/1").status_code == 200


@pytest.mark.parametrize("path", ["/books", "/books/1"])
@pytest.mark.parametrize(
    ("state", "status_code"),
    [("signed-out", 401), ("no-profile", 409), ("not-active", 403)],
)
def test_others_cannot_read(
    api: TestClient,  # noqa: F811
    database: Engine,
    path: str,
    state: str,
    status_code: int,
) -> None:
    if state == "not-active":
        make_role(api, database, "student")
        change(database, "is_active = false")
    headers = {} if state == "signed-out" else signed_in()

    assert api.get(path, headers=headers).status_code == status_code


def test_a_student_needs_no_student_id(student: TestClient) -> None:
    assert student.get("/me").json()["needs_student_id"] is True
    assert student.get("/books").status_code == 200


# Retired books


@pytest.mark.parametrize(
    "params",
    [{}, {"q": "data"}, {"subject": MATHEMATICS}, {"available_only": False}],
)
def test_students_never_get_retired_books(
    student: TestClient, params: dict[str, Any]
) -> None:
    assert "Old Data Handbook" not in titles(student, **params)


def test_a_retired_book_is_not_found_for_a_student(student: TestClient) -> None:
    response = student.get("/books/4")

    assert response.status_code == 404
    assert response.json() == student.get("/books/99").json()


def test_staff_see_retired_books_marked(shelf: TestClient) -> None:
    book = shelf.get("/books/4").json()

    assert titles(shelf) == EVERY
    assert (book["is_retired"], book["copies_available"]) == (True, 0)


def test_active_books_have_every_copy_available(student: TestClient) -> None:
    assert student.get("/books/1").json()["copies_available"] == 5


def test_available_only_leaves_out_retired_books(shelf: TestClient) -> None:
    assert titles(shelf, available_only=True) == ACTIVE


# Search


@pytest.mark.parametrize(
    ("q", "found"),
    [
        ("clean", ["Clean Code"]),
        ("TRUCT", ["Data Structures"]),
        ("cruz", ["Data Structures"]),
        # Found in one title's author and in another's author.
        ("martin", ["Clean Code", "Linear Algebra"]),
        ("  clean    code ", ["Clean Code"]),
        # The text is matched as one piece.
        ("martin clean", []),
        ("zebra", []),
        ("", ACTIVE),
        ("   ", ACTIVE),
        # These are ordinary characters, not wildcards.
        ("%", []),
        ("_", []),
        ("\\", []),
        ("' OR 1=1 --", []),
        ("cle\x00an", ["Clean Code"]),
    ],
)
def test_search_by_title_or_author(student: TestClient, q: str, found: list[str]) -> None:
    assert titles(student, q=q) == found


def test_special_characters_are_found_as_written(shelf: TestClient) -> None:
    for title in ("100% Effort", "snake_case"):
        shelf.post("/books", json={"title": title, "author": "A", "subject": COMPUTING})

    assert titles(shelf, q="%") == ["100% Effort"]
    assert titles(shelf, q="_") == ["snake_case"]


def test_search_by_subject(student: TestClient) -> None:
    assert titles(student, subject=MATHEMATICS) == ["Linear Algebra"]


def test_filters_work_together(shelf: TestClient) -> None:
    assert titles(shelf, q="data", subject=MATHEMATICS) == ["Old Data Handbook"]
    assert titles(shelf, q="data", subject=MATHEMATICS, available_only=True) == []


def test_the_total_counts_every_match(student: TestClient) -> None:
    page = student.get("/books", params={"q": "a", "page_size": 1, "page": 2}).json()

    assert [book["title"] for book in page["items"]] == ["Data Structures"]
    assert page["total"] == 3


@pytest.mark.parametrize(
    "params",
    [{"subject": "Astrology"}, {"q": "x" * 301}, {"available_only": "maybe"}],
)
def test_wrong_search_input_is_refused(student: TestClient, params: dict[str, str]) -> None:
    response = student.get("/books", params=params)

    assert response.status_code == 422
    assert "input" not in response.json()["detail"][0]


def test_the_longest_search_is_accepted(student: TestClient) -> None:
    assert titles(student, q="x" * 300) == []
