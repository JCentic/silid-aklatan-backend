import pytest

from tests.db_safety import UnsafeTestDatabase, check_test_database_url

GOOD_URL = "postgresql+psycopg://user:private-password@localhost:5432/silid_aklatan_test"


@pytest.mark.parametrize("host", ["localhost", "127.0.0.1", "[::1]"])
def test_local_test_database_is_allowed(host: str) -> None:
    check_test_database_url(GOOD_URL.replace("localhost", host), {})


@pytest.mark.parametrize(
    "url",
    [
        GOOD_URL.replace("localhost", "db.example.com"),
        GOOD_URL.replace("silid_aklatan_test", "silid_aklatan_dev"),
        GOOD_URL.replace("postgresql+psycopg", "postgresql"),
        GOOD_URL + "?host=db.example.com",
        GOOD_URL + "?dbname=postgres",
        "postgresql+psycopg:///silid_aklatan_test",
        "private-password is not an address",
    ],
)
def test_unsafe_database_is_refused_without_showing_the_password(url: str) -> None:
    with pytest.raises(UnsafeTestDatabase) as caught:
        check_test_database_url(url, {})

    assert "private-password" not in str(caught.value)


@pytest.mark.parametrize("variable", ["PGHOSTADDR", "PGSERVICE"])
def test_variables_that_redirect_the_connection_are_refused(variable: str) -> None:
    with pytest.raises(UnsafeTestDatabase):
        check_test_database_url(GOOD_URL, {variable: "something"})
