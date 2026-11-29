import os
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

# Fixed test values. They must be set before the app is imported.
# Environment variables win over a personal .env file.
ALLOWED_ORIGIN = "http://allowed.test"
os.environ["ALLOWED_ORIGINS"] = f'["{ALLOWED_ORIGIN}"]'

from app.main import app  # noqa: E402


@pytest.fixture
def client() -> Iterator[TestClient]:
    """A client that calls the app directly, without starting a server."""
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def allowed_origin() -> str:
    return ALLOWED_ORIGIN
