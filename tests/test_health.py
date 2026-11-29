import logging
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.dependencies import get_db
from app.main import app


@pytest.fixture
def database_is_down() -> Iterator[None]:
    """Gives the app a database where nothing is listening."""
    broken = create_engine(
        "postgresql+psycopg://user:private-password@127.0.0.1:1/private_database",
        connect_args={"connect_timeout": 2},
        hide_parameters=True,
    )

    def broken_db() -> Iterator[Session]:
        with Session(broken) as session:
            yield session

    app.dependency_overrides[get_db] = broken_db
    yield
    app.dependency_overrides.clear()
    broken.dispose()


def test_health_needs_no_sign_in(client: TestClient) -> None:
    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_health_works_when_database_is_down(client: TestClient, database_is_down: None) -> None:
    assert client.get("/health").status_code == 200


def test_database_health_works(client: TestClient, test_database_url: str) -> None:
    response = client.get("/health/db")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_database_health_reports_503_without_private_details(
    client: TestClient, database_is_down: None, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.WARNING):
        response = client.get("/health/db")

    assert response.status_code == 503
    assert response.json() == {"detail": "Database unavailable"}
    assert "OperationalError" in caplog.text
    for private in ("private-password", "private_database", "127.0.0.1"):
        assert private not in response.text
        assert private not in caplog.text
