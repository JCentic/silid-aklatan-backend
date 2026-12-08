"""Account search, role change, student ID fix, and change log tests.

They use the local test database and throwaway tokens.
"""

import uuid
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session

from app.models.profile import Profile, Role
from app.services import accounts
from tests.test_auth import USER_ID, bearer
from tests.test_borrowing import add_books, make_student, sample
from tests.test_profiles import OTHER_EMAIL, OTHER_ID, api, change, signed_in  # noqa: F401

STUDENT_EMAIL = "private-student@dnsc.edu.ph"
STUDENT_ID = "2023-00001"
NEW_ID = "2023-99999"
STUDENT = signed_in(USER_ID, STUDENT_EMAIL)
STAFF = signed_in(OTHER_ID, OTHER_EMAIL)
REASON = "Typo at sign-up"


@pytest.fixture
def people(api: TestClient, database: Engine) -> TestClient:  # noqa: F811
    """USER_ID is a student with a saved ID. OTHER_ID has a profile; tests pick its role."""
    add_books(database, 2)
    make_student(api, database, USER_ID, STUDENT_EMAIL, 1)
    assert api.get("/me", headers=STAFF).status_code == 200
    return api


def as_role(database: Engine, role: str) -> dict[str, str]:
    """Give OTHER_ID this role and return its sign-in header."""
    change(database, f"role = '{role}'", OTHER_ID)
    return STAFF


def search(client: TestClient, headers: dict[str, str], **body):
    return client.post("/accounts/search", json=body, headers=headers)


def set_role(client: TestClient, headers: dict[str, str], role: str, user_id: str = USER_ID):
    return client.put(
        f"/accounts/{user_id}/role", json={"role": role, "reason": REASON}, headers=headers
    )


def fix_id(
    client: TestClient, headers: dict[str, str], student_id: str = NEW_ID, user_id: str = USER_ID
):
    return client.put(
        f"/accounts/{user_id}/student-id",
        json={"student_id": student_id, "reason": REASON},
        headers=headers,
    )


def column(database: Engine, name: str, user_id: str = USER_ID):
    with database.connect() as connection:
        return connection.scalar(
            text(f"SELECT {name} FROM public.profiles WHERE id = :id"), {"id": user_id}
        )


def log_rows(database: Engine) -> list[tuple]:
    with database.connect() as connection:
        return list(
            connection.execute(
                text(
                    "SELECT profile_id::text, changed_by::text, field, old_value, new_value,"
                    " reason FROM public.profile_changes ORDER BY id"
                )
            )
        )


# Who may use the endpoints


@pytest.mark.parametrize(
    ("headers", "status_code"),
    [({}, 401), (bearer("not-a-token"), 401), (STUDENT, 403)],
    ids=["no-token", "bad-token", "student"],
)
def test_only_staff_may_search_and_fix(
    people: TestClient, database: Engine, headers: dict[str, str], status_code: int
) -> None:
    assert search(people, headers).status_code == status_code
    assert fix_id(people, headers).status_code == status_code
    assert column(database, "student_id") == STUDENT_ID


@pytest.mark.parametrize("role", ["student", "librarian"])
def test_only_admins_may_change_roles_and_read_the_log(
    people: TestClient, database: Engine, role: str
) -> None:
    headers = as_role(database, role)

    assert set_role(people, headers, "librarian").status_code == 403
    assert people.get("/account-changes", headers=headers).status_code == 403
    assert column(database, "role") == "student"


def test_staff_who_are_turned_off_are_refused(people: TestClient, database: Engine) -> None:
    headers = as_role(database, "admin")
    change(database, "is_active = false", OTHER_ID)

    assert search(people, headers).status_code == 403
    assert set_role(people, headers, "librarian").status_code == 403
    assert fix_id(people, headers).status_code == 403


# Finding accounts


def test_an_admin_sees_every_account(people: TestClient, database: Engine) -> None:
    found = search(people, as_role(database, "admin")).json()

    assert found["total"] == 2
    assert {item["email"] for item in found["items"]} == {STUDENT_EMAIL, OTHER_EMAIL}


def test_a_librarian_sees_only_students(people: TestClient, database: Engine) -> None:
    found = search(people, as_role(database, "librarian")).json()

    assert found["total"] == 1
    assert found["items"][0] == {
        "user_id": USER_ID,
        "email": STUDENT_EMAIL,
        "name": "Private Name",
        "role": "student",
        "student_id": STUDENT_ID,
        "is_active": True,
    }


@pytest.mark.parametrize(("q", "total"), [("PRIVATE-STU", 1), ("00001", 1), ("dnsc", 2), ("%", 0)])
def test_search_matches_part_of_an_email_or_student_id(
    people: TestClient, database: Engine, q: str, total: int
) -> None:
    assert search(people, as_role(database, "admin"), q=q).json()["total"] == total


def test_search_pages(people: TestClient, database: Engine) -> None:
    second = search(people, as_role(database, "admin"), page=2, page_size=1).json()

    assert second["total"] == 2
    assert len(second["items"]) == 1


# Changing a role


def test_an_admin_makes_a_student_a_librarian(people: TestClient, database: Engine) -> None:
    response = set_role(people, as_role(database, "admin"), "librarian")

    assert response.status_code == 200
    assert response.json()["role"] == "librarian"
    assert log_rows(database) == [(USER_ID, OTHER_ID, "role", "student", "librarian", REASON)]
    # It works on the new librarian's next request.
    assert people.get("/me", headers=STUDENT).json()["role"] == "librarian"
    assert people.get("/borrow-requests", headers=STUDENT).status_code == 200


def test_an_admin_can_make_another_admin(people: TestClient, database: Engine) -> None:
    assert set_role(people, as_role(database, "admin"), "admin").status_code == 200
    assert people.get("/account-changes", headers=STUDENT).status_code == 200


def test_an_admin_cannot_change_their_own_role(people: TestClient, database: Engine) -> None:
    response = set_role(people, as_role(database, "admin"), "student", OTHER_ID)

    assert response.status_code == 409
    assert response.json() == {"detail": "You cannot change your own role"}
    assert column(database, "role", OTHER_ID) == "admin"
    assert log_rows(database) == []


def test_the_same_role_is_refused(people: TestClient, database: Engine) -> None:
    assert set_role(people, as_role(database, "admin"), "student").status_code == 409
    assert log_rows(database) == []


@pytest.mark.parametrize("status", ["Requested", "Ready for pickup", "Borrowed"])
def test_a_student_holding_books_keeps_their_role(
    people: TestClient, database: Engine, status: str
) -> None:
    sample(database, 1, status=status)

    response = set_role(people, as_role(database, "admin"), "librarian")

    assert response.status_code == 409
    assert "Close them first" in response.json()["detail"]
    assert column(database, "role") == "student"


def test_a_student_with_only_closed_records_can_move(
    people: TestClient, database: Engine
) -> None:
    sample(database, 1, status="Returned")
    sample(database, 2, status="Cancelled")

    assert set_role(people, as_role(database, "admin"), "librarian").status_code == 200


def test_a_librarian_made_a_student_is_asked_for_an_id(
    people: TestClient, database: Engine
) -> None:
    third = str(uuid.UUID(int=3))
    headers = signed_in(third, "third@dnsc.edu.ph")
    people.get("/me", headers=headers)
    change(database, "role = 'librarian'", third)

    assert set_role(people, as_role(database, "admin"), "student", third).status_code == 200
    assert people.get("/me", headers=headers).json()["needs_student_id"] is True


def test_an_unknown_account_is_not_found(people: TestClient, database: Engine) -> None:
    response = set_role(people, as_role(database, "admin"), "librarian", str(uuid.UUID(int=7)))

    assert response.status_code == 404


@pytest.mark.parametrize(
    "body",
    [
        {"role": "owner", "reason": REASON},
        {"role": "librarian", "reason": "  x "},
        {"role": "librarian", "reason": "x" * 201},
        {"role": "librarian"},
        {"role": "librarian", "reason": REASON, "extra": 1},
    ],
)
def test_a_bad_role_change_is_refused(
    people: TestClient, database: Engine, body: dict
) -> None:
    headers = as_role(database, "admin")

    response = people.put(f"/accounts/{USER_ID}/role", json=body, headers=headers)

    assert response.status_code == 422
    assert column(database, "role") == "student"


def test_two_admins_changing_each_other_leave_one_admin(
    people: TestClient, database: Engine
) -> None:
    as_role(database, "admin")
    change(database, "role = 'admin'", USER_ID)
    start = Barrier(2)

    def demote(caller_id: str, target_id: str) -> str:
        with Session(database) as db:
            caller = db.get(Profile, uuid.UUID(caller_id))
            start.wait(timeout=10)
            try:
                accounts.change_role(db, caller, uuid.UUID(target_id), Role.LIBRARIAN, REASON)
            except accounts.CallerChangedError:
                return "refused"
            return "ok"

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = sorted(pool.map(demote, [OTHER_ID, USER_ID], [USER_ID, OTHER_ID]))

    assert results == ["ok", "refused"]
    assert sorted([column(database, "role"), column(database, "role", OTHER_ID)]) == [
        "admin",
        "librarian",
    ]


# Fixing a student ID


@pytest.mark.parametrize("role", ["librarian", "admin"])
def test_staff_fix_a_student_id(people: TestClient, database: Engine, role: str) -> None:
    response = fix_id(people, as_role(database, role))

    assert response.status_code == 200
    assert response.json()["student_id"] == NEW_ID
    assert log_rows(database) == [(USER_ID, OTHER_ID, "student_id", STUDENT_ID, NEW_ID, REASON)]


def test_a_missing_id_can_be_filled_in(people: TestClient, database: Engine) -> None:
    change(database, "student_id = NULL")

    assert fix_id(people, as_role(database, "librarian")).status_code == 200
    assert log_rows(database)[0][3] is None


def test_the_student_still_cannot_change_it(people: TestClient, database: Engine) -> None:
    fix_id(people, as_role(database, "librarian"))

    response = people.put("/me/student-id", json={"student_id": "2023-11111"}, headers=STUDENT)

    assert response.status_code == 409
    assert column(database, "student_id") == NEW_ID


def test_a_taken_student_id_is_refused(people: TestClient, database: Engine) -> None:
    make_student(people, database, str(uuid.UUID(int=5)), "student5@dnsc.edu.ph", 5)

    response = fix_id(people, as_role(database, "librarian"), "2023-00005")

    assert response.status_code == 409
    assert response.json() == {"detail": "This student ID is already used by another account"}
    assert column(database, "student_id") == STUDENT_ID
    assert log_rows(database) == []


def test_the_same_student_id_is_refused(people: TestClient, database: Engine) -> None:
    assert fix_id(people, as_role(database, "librarian"), STUDENT_ID).status_code == 409
    assert log_rows(database) == []


def test_only_a_student_has_an_id_to_fix(people: TestClient, database: Engine) -> None:
    third = str(uuid.UUID(int=3))
    people.get("/me", headers=signed_in(third, "third@dnsc.edu.ph"))
    change(database, "role = 'librarian'", third)

    # A librarian is not told that a staff account exists.
    assert fix_id(people, as_role(database, "librarian"), user_id=third).status_code == 404
    assert fix_id(people, as_role(database, "admin"), user_id=third).status_code == 409
    assert log_rows(database) == []


@pytest.mark.parametrize("student_id", ["abc", "12", "1" * 21])
def test_a_bad_student_id_is_refused(
    people: TestClient, database: Engine, student_id: str
) -> None:
    response = fix_id(people, as_role(database, "librarian"), student_id)

    assert response.status_code == 422
    assert student_id not in response.text


# The change log


def test_the_change_log_is_newest_first(people: TestClient, database: Engine) -> None:
    headers = as_role(database, "admin")
    fix_id(people, headers)
    set_role(people, headers, "librarian")

    log = people.get("/account-changes", headers=headers).json()

    assert log["total"] == 2
    assert [item["field"] for item in log["items"]] == ["role", "student_id"]
    first = log["items"][0]
    assert first["account"] == {"user_id": USER_ID, "name": "Private Name", "email": STUDENT_EMAIL}
    assert first["changed_by"]["user_id"] == OTHER_ID
    assert (first["old_value"], first["new_value"], first["reason"]) == (
        "student",
        "librarian",
        REASON,
    )
