from fastapi.testclient import TestClient

from app.main import app


def test_app_loads() -> None:
    assert app.title == "Silid Aklatan API"


def test_openapi_schema_is_served(client: TestClient) -> None:
    response = client.get("/openapi.json")

    assert response.status_code == 200
