import logging
from collections.abc import Iterator

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app.main import create_app

# Stands for private data that ends up inside an error's text.
PRIVATE_TEXT = "private-student@dnsc.edu.ph"


@pytest.fixture
def error_client(allowed_origin: str) -> Iterator[TestClient]:
    """A separate app with test-only routes, so the real app is not changed."""
    app = create_app([allowed_origin])

    @app.get("/test/crash/{student_id}")
    def crash(student_id: str) -> None:
        raise ValueError(f"{PRIVATE_TEXT} {student_id}")

    @app.get("/test/missing")
    def missing() -> None:
        raise HTTPException(status_code=404, detail="Book not found")

    @app.get("/test/number/{number}")
    def number_route(number: int) -> int:
        return number

    with TestClient(app) as test_client:
        yield test_client


def test_unexpected_error_uses_the_error_format(error_client: TestClient) -> None:
    response = error_client.get("/test/crash/private-id")

    assert response.status_code == 500
    assert response.json() == {"detail": "Internal server error"}


def test_unexpected_error_can_be_read_by_a_listed_origin(
    error_client: TestClient, allowed_origin: str
) -> None:
    response = error_client.get("/test/crash/private-id", headers={"Origin": allowed_origin})

    assert response.status_code == 500
    assert response.headers["access-control-allow-origin"] == allowed_origin


def test_unexpected_error_is_logged_without_private_data(
    error_client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.ERROR):
        response = error_client.get("/test/crash/private-id")

    assert "ValueError" in caplog.text
    assert "/test/crash/{student_id}" in caplog.text
    app_log = "\n".join(r.getMessage() for r in caplog.records if r.name == "app.errors")
    for private in (PRIVATE_TEXT, "private-id"):
        assert private not in response.text
        assert private not in app_log


def test_expected_error_keeps_the_detail_shape(error_client: TestClient) -> None:
    response = error_client.get("/test/missing")

    assert response.status_code == 404
    assert response.json() == {"detail": "Book not found"}


def test_input_error_has_a_list_in_detail(error_client: TestClient) -> None:
    response = error_client.get("/test/number/abc")

    assert response.status_code == 422
    assert isinstance(response.json()["detail"], list)
