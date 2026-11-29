"""Stops the tests from touching any database that is not a local test database."""

from collections.abc import Mapping

from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError

LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}

# The PostgreSQL client library reads these, and they can send a "localhost"
# connection somewhere else.
REDIRECTING_VARIABLES = ("PGHOSTADDR", "PGSERVICE")


class UnsafeTestDatabase(Exception):
    """The message never includes the address or the password."""


def check_test_database_url(url: str, environment: Mapping[str, str]) -> None:
    try:
        parsed = make_url(url)
    except (ArgumentError, ValueError):
        raise UnsafeTestDatabase("TEST_DATABASE_URL is not a valid address.") from None

    if parsed.drivername != "postgresql+psycopg":
        raise UnsafeTestDatabase("TEST_DATABASE_URL must start with 'postgresql+psycopg://'.")
    if parsed.query:
        # Options after "?" can replace the host or the database name.
        raise UnsafeTestDatabase("TEST_DATABASE_URL must not have options after '?'.")
    if parsed.host not in LOCAL_HOSTS:
        raise UnsafeTestDatabase("The test database must be on this computer.")
    if not (parsed.database or "").endswith("_test"):
        raise UnsafeTestDatabase("The test database name must end in '_test'.")
    if any(environment.get(name) for name in REDIRECTING_VARIABLES):
        raise UnsafeTestDatabase(
            f"Unset {' and '.join(REDIRECTING_VARIABLES)} before running the tests."
        )
