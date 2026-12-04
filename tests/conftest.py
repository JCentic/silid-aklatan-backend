import os
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import Engine, create_engine, text

from alembic import command
from alembic.config import Config
from app.config import ENV_FILE
from tests.db_safety import UnsafeTestDatabase, check_test_database_url

ALEMBIC_INI = Path(__file__).resolve().parent.parent / "alembic.ini"


class TestDatabaseSettings(BaseSettings):
    """Only the tests use this setting. It comes from the environment or .env."""

    __test__ = False  # Not a test class, even though the name starts with "Test".

    model_config = SettingsConfigDict(env_file=ENV_FILE, extra="ignore")

    test_database_url: SecretStr | None = None


_secret = TestDatabaseSettings().test_database_url
TEST_DATABASE_URL = _secret.get_secret_value() if _secret else None

# Check the test database before any test can change data.
if TEST_DATABASE_URL:
    try:
        check_test_database_url(TEST_DATABASE_URL, os.environ)
    except UnsafeTestDatabase as problem:
        pytest.exit(f"Tests stopped. {problem}", returncode=1)

# Fixed test values. They must be set before the app is imported.
# Environment variables win over a personal .env file, so the tests never use
# the development or Supabase database in DATABASE_URL.
ALLOWED_ORIGIN = "http://allowed.test"
os.environ["ALLOWED_ORIGINS"] = f'["{ALLOWED_ORIGIN}"]'
# A made-up project address. The tests never call Supabase.
os.environ["SUPABASE_URL"] = "https://test.supabase.co"
os.environ["DATABASE_URL"] = (
    TEST_DATABASE_URL or "postgresql+psycopg://unused:unused@localhost:1/unused_test"
)

from app.main import app  # noqa: E402


@pytest.fixture
def client() -> Iterator[TestClient]:
    """A client that calls the app directly, without starting a server."""
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def allowed_origin() -> str:
    return ALLOWED_ORIGIN


@pytest.fixture
def test_database_url() -> str:
    """For database tests. A missing setting fails them; they are never skipped."""
    if not TEST_DATABASE_URL:
        pytest.fail("Set TEST_DATABASE_URL in .env. See the README.")
    return TEST_DATABASE_URL


@pytest.fixture(scope="session")
def migrated_database() -> str:
    """Brings the test database up to the newest migration, once per test run."""
    if not TEST_DATABASE_URL:
        pytest.fail("Set TEST_DATABASE_URL in .env. See the README.")
    config = Config(str(ALEMBIC_INI))
    config.attributes["database_url"] = TEST_DATABASE_URL
    command.upgrade(config, "head")
    return TEST_DATABASE_URL


@pytest.fixture
def database(migrated_database: str) -> Iterator[Engine]:
    """The test database with empty tables."""
    engine = create_engine(migrated_database, hide_parameters=True)
    with engine.begin() as connection:
        connection.execute(text("TRUNCATE public.transactions, public.profiles, public.books RESTART IDENTITY"))
    yield engine
    engine.dispose()
