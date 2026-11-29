import pytest

from app.config import load_settings


def test_missing_setting_is_named(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("ALLOWED_ORIGINS")

    with pytest.raises(RuntimeError, match="ALLOWED_ORIGINS"):
        load_settings(env_file=None)


def test_missing_database_url_is_named(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DATABASE_URL")

    with pytest.raises(RuntimeError, match="DATABASE_URL"):
        load_settings(env_file=None)


def test_wrong_database_url_is_refused_without_showing_its_value(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgresql://user:private-value@localhost/db")

    with pytest.raises(RuntimeError) as caught:
        load_settings(env_file=None)

    assert "DATABASE_URL" in str(caught.value)
    assert "private-value" not in str(caught.value)


def test_database_password_is_hidden_when_settings_are_printed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://user:private-value@localhost/db")

    assert "private-value" not in repr(load_settings(env_file=None))


@pytest.mark.parametrize(
    "bad_value",
    [
        "not-json-private-value",
        '["*", "http://private-value.test"]',
        '["http://private-value.test/"]',
    ],
)
def test_bad_setting_is_refused_without_showing_its_value(
    monkeypatch: pytest.MonkeyPatch, bad_value: str
) -> None:
    monkeypatch.setenv("ALLOWED_ORIGINS", bad_value)

    with pytest.raises(RuntimeError) as caught:
        load_settings(env_file=None)

    message = str(caught.value)
    assert "allowed_origins" in message.lower()
    assert "private-value" not in message
