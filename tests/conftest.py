from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from app.main import app


@pytest.fixture
def client() -> Iterator[TestClient]:
    """A client that calls the app directly, without starting a server."""
    with TestClient(app) as test_client:
        yield test_client
