"""Sign-in tests. Tokens are signed with throwaway keys, so Supabase is never called."""

import logging
import time
from collections.abc import Iterator
from typing import Any

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi.testclient import TestClient
from jwt import PyJWKClient
from jwt.algorithms import ECAlgorithm
from jwt.exceptions import PyJWKClientConnectionError
from sqlalchemy import Engine

from app.auth import create_jwk_client, get_jwk_client
from app.main import app

SUPABASE_URL = "https://test.supabase.co"  # Same value as in conftest.py.
ISSUER = f"{SUPABASE_URL}/auth/v1"
KEY_ID = "test-key"
USER_ID = "11111111-2222-3333-4444-555555555555"
EMAIL = "private-student@dnsc.edu.ph"
SHARED_SECRET = "a-shared-secret-that-is-long-enough-for-hs256"

PRIVATE_KEY = ec.generate_private_key(ec.SECP256R1())
OTHER_PRIVATE_KEY = ec.generate_private_key(ec.SECP256R1())


class LocalJWKClient(PyJWKClient):
    """The real key lookup, with the download replaced by a local key set."""

    def __init__(self) -> None:
        super().__init__(f"{ISSUER}/.well-known/jwks.json")

    def fetch_data(self) -> Any:
        public_jwk = ECAlgorithm.to_jwk(PRIVATE_KEY.public_key(), as_dict=True)
        return {"keys": [{**public_jwk, "kid": KEY_ID, "alg": "ES256", "use": "sig"}]}


class UnreachableJWKClient(PyJWKClient):
    """Acts as if Supabase cannot be reached."""

    def __init__(self) -> None:
        super().__init__(f"{ISSUER}/.well-known/jwks.json")

    def fetch_data(self) -> Any:
        raise PyJWKClientConnectionError("connection failed")


def claims(**changes: Any) -> dict[str, Any]:
    """The claims of a good token. A change set to None removes that claim."""
    values: dict[str, Any] = {
        "sub": USER_ID,
        "email": EMAIL,
        "iss": ISSUER,
        "aud": "authenticated",
        "exp": int(time.time()) + 300,
    }
    values.update(changes)
    return {name: value for name, value in values.items() if value is not None}


def make_token(
    key: Any = PRIVATE_KEY,
    algorithm: str = "ES256",
    kid: str = KEY_ID,
    **changes: Any,
) -> str:
    return jwt.encode(claims(**changes), key, algorithm=algorithm, headers={"kid": kid})


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def auth_client(client: TestClient, database: Engine) -> Iterator[TestClient]:
    jwk_client = LocalJWKClient()
    app.dependency_overrides[get_jwk_client] = lambda: jwk_client
    yield client
    app.dependency_overrides.pop(get_jwk_client, None)


# Allowed


@pytest.mark.parametrize("email", [EMAIL, "Private.Student@DNSC.EDU.PH"])
def test_school_account_can_read_its_own_identity(auth_client: TestClient, email: str) -> None:
    response = auth_client.get("/auth/me", headers=bearer(make_token(email=email)))

    assert response.status_code == 200
    assert response.json() == {"user_id": USER_ID, "email": email}


# Refused: not signed in


@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"Authorization": "Bearer"},
        {"Authorization": "Basic dXNlcjpwYXNz"},
        {"Authorization": "not-a-bearer-header"},
        {"Authorization": "Bearer not-a-token"},
    ],
)
def test_missing_or_malformed_header_is_refused(
    auth_client: TestClient, headers: dict[str, str]
) -> None:
    response = auth_client.get("/auth/me", headers=headers)

    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"
    assert isinstance(response.json()["detail"], str)


@pytest.mark.parametrize(
    "token_options",
    [
        pytest.param({"exp": 1}, id="expired"),
        pytest.param({"key": OTHER_PRIVATE_KEY}, id="wrong-signature"),
        pytest.param({"kid": "unknown-key"}, id="unknown-key-id"),
        pytest.param({"iss": "https://other.supabase.co/auth/v1"}, id="wrong-issuer"),
        pytest.param({"aud": "anon"}, id="wrong-audience"),
        pytest.param({"key": SHARED_SECRET, "algorithm": "HS256"}, id="shared-secret"),
        pytest.param({"key": None, "algorithm": "none"}, id="unsigned"),
        pytest.param({"sub": " "}, id="blank-user-id"),
    ],
)
def test_untrusted_token_is_refused(
    auth_client: TestClient, token_options: dict[str, Any]
) -> None:
    response = auth_client.get("/auth/me", headers=bearer(make_token(**token_options)))

    assert response.status_code == 401
    assert response.json() == {"detail": "Invalid or expired token"}


@pytest.mark.parametrize("claim", ["exp", "iss", "aud", "sub"])
def test_token_without_a_required_claim_is_refused(auth_client: TestClient, claim: str) -> None:
    response = auth_client.get("/auth/me", headers=bearer(make_token(**{claim: None})))

    assert response.status_code == 401


# Refused: signed in with the wrong kind of account


@pytest.mark.parametrize(
    "email",
    [
        None,
        "",
        "someone@gmail.com",
        "someone@student.dnsc.edu.ph",
        "someone@notdnsc.edu.ph",
        "someone@dnsc.edu.ph.example.com",
        "someone@gmail.com@dnsc.edu.ph",
        "@dnsc.edu.ph",
        "some one@dnsc.edu.ph",
    ],
)
def test_other_email_is_forbidden(auth_client: TestClient, email: str | None) -> None:
    response = auth_client.get("/auth/me", headers=bearer(make_token(email=email)))

    assert response.status_code == 403
    assert response.json() == {"detail": "A @dnsc.edu.ph email address is required"}


# Limits


@pytest.mark.parametrize(
    ("token_options", "status_code"),
    [
        pytest.param({"exp": 1}, 401, id="expired"),
        pytest.param({"email": "private-student@gmail.com"}, 403, id="other-email"),
    ],
)
def test_refusal_shows_no_token_or_email(
    auth_client: TestClient,
    caplog: pytest.LogCaptureFixture,
    token_options: dict[str, Any],
    status_code: int,
) -> None:
    token = make_token(**token_options)

    with caplog.at_level(logging.DEBUG):
        response = auth_client.get("/auth/me", headers=bearer(token))

    assert response.status_code == status_code
    for private in (token, "private-student"):
        assert private not in response.text
        assert private not in caplog.text


def test_unreachable_key_server_gives_503_without_private_data(
    client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    app.dependency_overrides[get_jwk_client] = UnreachableJWKClient
    token = make_token()

    try:
        with caplog.at_level(logging.WARNING):
            response = client.get("/auth/me", headers=bearer(token))
    finally:
        app.dependency_overrides.pop(get_jwk_client, None)

    assert response.status_code == 503
    assert response.json() == {"detail": "Authentication service unavailable"}
    app_log = "\n".join(r.getMessage() for r in caplog.records if r.name == "app.auth")
    assert "PyJWKClientConnectionError" in app_log
    for private in (token, EMAIL, SUPABASE_URL):
        assert private not in response.text
        assert private not in app_log


def test_keys_come_from_the_project_address() -> None:
    assert create_jwk_client(SUPABASE_URL).uri == f"{ISSUER}/.well-known/jwks.json"
