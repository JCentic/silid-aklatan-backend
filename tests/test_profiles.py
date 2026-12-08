"""Profile and role tests. They use the local test database and throwaway tokens."""

import logging
import uuid
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from typing import Any

import pytest
from fastapi import Depends
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session

from app.auth import get_jwk_client
from app.dependencies import require_admin, require_librarian, require_staff
from app.main import app, create_app
from app.models.profile import Profile
from app.services import profiles
from tests.test_auth import EMAIL, USER_ID, LocalJWKClient, bearer, make_token

OTHER_ID = "99999999-8888-7777-6666-555555555555"
OTHER_EMAIL = "other-student@dnsc.edu.ph"
NAME = "Private Name"
STUDENT_ID = "2023-00123"


@pytest.fixture
def api(client: TestClient, database: Engine) -> Iterator[TestClient]:
    jwk_client = LocalJWKClient()
    app.dependency_overrides[get_jwk_client] = lambda: jwk_client
    yield client
    app.dependency_overrides.pop(get_jwk_client, None)


def signed_in(user_id: str = USER_ID, email: str = EMAIL, **claims: Any) -> dict[str, str]:
    claims.setdefault("user_metadata", {"full_name": NAME})
    return bearer(make_token(sub=user_id, email=email, **claims))


def change(database: Engine, assignment: str, user_id: str = USER_ID) -> None:
    """Stands for the changes that are made by hand until phase 16."""
    with database.begin() as connection:
        connection.execute(
            text(f"UPDATE public.profiles SET {assignment} WHERE id = :id"), {"id": user_id}
        )


def count_profiles(database: Engine) -> int:
    with database.connect() as connection:
        return connection.scalar(text("SELECT count(*) FROM public.profiles"))


def save_id(api: TestClient, student_id: str, headers: dict[str, str] | None = None):
    return api.put("/me/student-id", json={"student_id": student_id}, headers=headers or signed_in())


# GET /me


def test_first_call_makes_one_student_profile(api: TestClient, database: Engine) -> None:
    first = api.get("/me", headers=signed_in(email="Private-Student@DNSC.edu.ph"))
    second = api.get("/me", headers=signed_in())

    assert first.status_code == 200
    assert first.json() == {
        "user_id": USER_ID,
        "email": EMAIL,
        "name": NAME,
        "role": "student",
        "student_id": None,
        "needs_student_id": True,
    }
    assert second.json() == first.json()
    assert count_profiles(database) == 1


@pytest.mark.parametrize("metadata", [{}, {"full_name": "  "}, {"full_name": 5}, "text"])
def test_a_missing_name_is_left_empty(api: TestClient, metadata: Any) -> None:
    response = api.get("/me", headers=signed_in(user_metadata=metadata))

    assert response.json()["name"] is None


def test_the_token_cannot_choose_a_role(api: TestClient) -> None:
    headers = signed_in(user_metadata={"role": "admin"}, app_metadata={"role": "admin"})

    assert api.get("/me", headers=headers).json()["role"] == "student"


def test_each_user_reads_only_their_own_profile(api: TestClient) -> None:
    api.get("/me", headers=signed_in())

    response = api.get("/me", headers=signed_in(OTHER_ID, OTHER_EMAIL))

    assert response.json()["user_id"] == OTHER_ID
    assert response.json()["email"] == OTHER_EMAIL


def test_a_new_user_id_with_a_used_email_is_refused(api: TestClient, database: Engine) -> None:
    api.get("/me", headers=signed_in())

    response = api.get("/me", headers=signed_in(OTHER_ID, EMAIL))

    assert response.status_code == 409
    assert EMAIL not in response.text
    assert count_profiles(database) == 1


@pytest.mark.parametrize(
    ("headers", "status_code"),
    [
        pytest.param({}, 401, id="no-token"),
        pytest.param(bearer("not-a-token"), 401, id="bad-token"),
        pytest.param(signed_in("not-a-uuid"), 401, id="bad-user-id"),
        pytest.param(signed_in(email="someone@gmail.com"), 403, id="other-email"),
    ],
)
@pytest.mark.parametrize(("method", "path"), [("GET", "/me"), ("PUT", "/me/student-id")])
def test_callers_who_are_not_allowed_are_refused(
    api: TestClient,
    database: Engine,
    headers: dict[str, str],
    status_code: int,
    method: str,
    path: str,
) -> None:
    response = api.request(method, path, json={"student_id": STUDENT_ID}, headers=headers)

    assert response.status_code == status_code
    assert count_profiles(database) == 0


@pytest.mark.parametrize(
    ("method", "path"), [("GET", "/me"), ("PUT", "/me/student-id"), ("GET", "/auth/me")]
)
def test_an_account_that_is_not_active_is_refused(
    api: TestClient, database: Engine, method: str, path: str
) -> None:
    api.get("/me", headers=signed_in())
    change(database, "is_active = false")

    response = api.request(method, path, json={"student_id": STUDENT_ID}, headers=signed_in())

    assert response.status_code == 403
    assert response.json() == {"detail": "This account is not active"}


def test_sign_in_check_does_not_make_a_profile(api: TestClient, database: Engine) -> None:
    assert api.get("/auth/me", headers=signed_in()).status_code == 200
    assert count_profiles(database) == 0


# PUT /me/student-id


def test_a_student_saves_a_student_id(api: TestClient) -> None:
    api.get("/me", headers=signed_in())

    response = save_id(api, f"  {STUDENT_ID}  ")

    assert response.status_code == 200
    assert response.json()["student_id"] == STUDENT_ID
    assert response.json()["needs_student_id"] is False
    assert api.get("/me", headers=signed_in()).json()["student_id"] == STUDENT_ID


@pytest.mark.parametrize("student_id", ["1234", "1" * 20])
def test_shortest_and_longest_ids_are_accepted(api: TestClient, student_id: str) -> None:
    api.get("/me", headers=signed_in())

    assert save_id(api, student_id).status_code == 200


@pytest.mark.parametrize("student_id", ["", "123", "1" * 21, "2023 00123", "ABC-123", "1234;"])
def test_a_wrong_format_is_refused_without_repeating_it(api: TestClient, student_id: str) -> None:
    api.get("/me", headers=signed_in())

    response = save_id(api, student_id)

    assert response.status_code == 422
    assert isinstance(response.json()["detail"], list)
    assert "input" not in response.json()["detail"][0]


def test_a_student_id_is_saved_only_once(api: TestClient) -> None:
    api.get("/me", headers=signed_in())
    save_id(api, STUDENT_ID)

    response = save_id(api, "2023-99999")

    assert response.status_code == 409
    assert api.get("/me", headers=signed_in()).json()["student_id"] == STUDENT_ID


def test_a_used_student_id_is_refused_without_private_data(
    api: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    other = signed_in(OTHER_ID, OTHER_EMAIL)
    api.get("/me", headers=signed_in())
    api.get("/me", headers=other)
    save_id(api, STUDENT_ID)

    with caplog.at_level(logging.DEBUG):
        response = save_id(api, STUDENT_ID, other)

    assert response.status_code == 409
    assert api.get("/me", headers=other).json()["student_id"] is None
    for private in (STUDENT_ID, EMAIL, OTHER_EMAIL, NAME):
        assert private not in response.text
        assert private not in caplog.text


def test_saving_without_a_profile_is_refused(api: TestClient) -> None:
    response = save_id(api, STUDENT_ID)

    assert response.status_code == 409
    assert response.json() == {"detail": "No profile yet. Call GET /me first."}


@pytest.mark.parametrize("role", ["librarian", "admin"])
def test_staff_cannot_save_a_student_id(api: TestClient, database: Engine, role: str) -> None:
    api.get("/me", headers=signed_in())
    change(database, f"role = '{role}'")

    assert save_id(api, STUDENT_ID).status_code == 403
    assert api.get("/me", headers=signed_in()).json()["needs_student_id"] is False


def test_a_browser_may_send_put(client: TestClient, allowed_origin: str) -> None:
    response = client.options(
        "/me/student-id",
        headers={"Origin": allowed_origin, "Access-Control-Request-Method": "PUT"},
    )

    assert response.status_code == 200


# The shared role check, on routes that exist only here


@pytest.fixture
def role_api(database: Engine, allowed_origin: str) -> Iterator[TestClient]:
    test_app = create_app([allowed_origin])

    @test_app.get("/test/staff", dependencies=[Depends(require_staff)])
    def staff_only() -> None:
        return None

    @test_app.get("/test/librarian", dependencies=[Depends(require_librarian)])
    def librarian_only() -> None:
        return None

    @test_app.get("/test/admin", dependencies=[Depends(require_admin)])
    def admin_only() -> None:
        return None

    jwk_client = LocalJWKClient()
    test_app.dependency_overrides[get_jwk_client] = lambda: jwk_client
    with TestClient(test_app) as test_client:
        yield test_client


@pytest.mark.parametrize(
    ("role", "librarian_status", "staff_status", "admin_status"),
    [("student", 403, 403, 403), ("librarian", 200, 200, 403), ("admin", 403, 200, 200)],
)
def test_role_check(
    api: TestClient,
    role_api: TestClient,
    database: Engine,
    role: str,
    librarian_status: int,
    staff_status: int,
    admin_status: int,
) -> None:
    api.get("/me", headers=signed_in())
    change(database, f"role = '{role}'")

    assert role_api.get("/test/librarian", headers=signed_in()).status_code == librarian_status
    assert role_api.get("/test/staff", headers=signed_in()).status_code == staff_status
    assert role_api.get("/test/admin", headers=signed_in()).status_code == admin_status


def test_role_check_refuses_a_caller_without_sign_in_or_profile(role_api: TestClient) -> None:
    assert role_api.get("/test/staff").status_code == 401
    assert role_api.get("/test/staff", headers=signed_in()).status_code == 409


# The table


def test_rls_is_on_for_profiles(database: Engine) -> None:
    with database.connect() as connection:
        assert connection.scalar(
            text("SELECT relrowsecurity FROM pg_class WHERE oid = to_regclass('public.profiles')")
        )


# Requests at the same moment, each with its own database connection


def run_together(database: Engine, jobs: list[Callable[[Session], Any]]) -> list[Any]:
    """Start the jobs together. Returns each result, or the error it raised."""
    start = Barrier(len(jobs))

    def run(job: Callable[[Session], Any]) -> Any:
        with Session(database) as db:
            db.connection()  # Connect first, so the jobs really overlap.
            start.wait(timeout=10)
            try:
                return job(db)
            except (profiles.StudentIdTakenError, profiles.StudentIdAlreadySetError) as error:
                return error

    with ThreadPoolExecutor(max_workers=len(jobs)) as pool:
        return list(pool.map(run, jobs))


def make_profile(database: Engine, user_id: str, email: str) -> None:
    with Session(database) as db:
        profiles.get_or_create_profile(db, uuid.UUID(user_id), email, None)


def test_first_requests_at_once_make_one_profile(database: Engine) -> None:
    def create(db: Session) -> Profile:
        return profiles.get_or_create_profile(db, uuid.UUID(USER_ID), EMAIL, None)

    results = run_together(database, [create] * 5)

    assert all(isinstance(result, Profile) for result in results)
    assert count_profiles(database) == 1


def test_two_accounts_cannot_take_one_student_id(database: Engine) -> None:
    make_profile(database, USER_ID, EMAIL)
    make_profile(database, OTHER_ID, OTHER_EMAIL)

    results = run_together(
        database,
        [
            lambda db, user_id=user_id: profiles.set_student_id(db, uuid.UUID(user_id), STUDENT_ID)
            for user_id in (USER_ID, OTHER_ID)
        ],
    )

    assert sum(isinstance(result, profiles.StudentIdTakenError) for result in results) == 1
    with database.connect() as connection:
        assert connection.scalar(text("SELECT count(student_id) FROM public.profiles")) == 1


def test_one_account_cannot_save_two_student_ids(database: Engine) -> None:
    make_profile(database, USER_ID, EMAIL)

    results = run_together(
        database,
        [
            lambda db, value=value: profiles.set_student_id(db, uuid.UUID(USER_ID), value)
            for value in ("2023-00001", "2023-00002")
        ],
    )

    assert sum(isinstance(result, profiles.StudentIdAlreadySetError) for result in results) == 1
