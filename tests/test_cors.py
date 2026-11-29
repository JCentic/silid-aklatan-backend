from fastapi.testclient import TestClient

OTHER_ORIGIN = "http://not-allowed.test"


def preflight(client: TestClient, origin: str):
    """The check request a browser sends before the real request."""
    return client.options(
        "/openapi.json",
        headers={
            "Origin": origin,
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "Authorization, Content-Type",
        },
    )


def test_listed_origin_gets_cors_header(client: TestClient, allowed_origin: str) -> None:
    response = client.get("/openapi.json", headers={"Origin": allowed_origin})

    assert response.headers["access-control-allow-origin"] == allowed_origin
    assert "access-control-allow-credentials" not in response.headers


def test_unlisted_origin_gets_no_cors_header(client: TestClient) -> None:
    response = client.get("/openapi.json", headers={"Origin": OTHER_ORIGIN})

    assert "access-control-allow-origin" not in response.headers


def test_preflight_works_for_listed_origin(client: TestClient, allowed_origin: str) -> None:
    response = preflight(client, allowed_origin)

    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == allowed_origin


def test_preflight_is_refused_for_unlisted_origin(client: TestClient) -> None:
    response = preflight(client, OTHER_ORIGIN)

    assert response.status_code == 400
    assert "access-control-allow-origin" not in response.headers
