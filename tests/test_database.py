from collections.abc import Iterator
from pathlib import Path

import pytest
from sqlalchemy import Engine, create_engine, text

from alembic import command
from alembic.config import Config
from app.dependencies import get_db

ALEMBIC_INI = Path(__file__).resolve().parent.parent / "alembic.ini"


@pytest.fixture
def engine(test_database_url: str) -> Iterator[Engine]:
    test_engine = create_engine(test_database_url, hide_parameters=True)
    yield test_engine
    test_engine.dispose()


@pytest.fixture
def alembic_config(test_database_url: str) -> Config:
    config = Config(str(ALEMBIC_INI))
    config.attributes["database_url"] = test_database_url
    return config


def current_version(engine: Engine) -> str | None:
    with engine.connect() as connection:
        return connection.scalar(text("SELECT version_num FROM public.alembic_version"))


def rls_is_on(engine: Engine, table: str) -> bool:
    with engine.connect() as connection:
        return connection.scalar(
            text("SELECT relrowsecurity FROM pg_class WHERE oid = to_regclass(:name)"),
            {"name": f"public.{table}"},
        )


def empty_database(engine: Engine, config: Config) -> None:
    """Only for the test database, which the safety check has already approved."""
    command.downgrade(config, "base")
    with engine.begin() as connection:
        connection.execute(text("DROP TABLE public.alembic_version"))


def test_app_can_run_a_query(test_database_url: str) -> None:
    sessions = get_db()
    session = next(sessions)

    assert session.scalar(text("SELECT 1")) == 1

    sessions.close()


def test_migrations_run_undo_and_run_again(engine: Engine, alembic_config: Config) -> None:
    command.upgrade(alembic_config, "head")
    empty_database(engine, alembic_config)

    command.upgrade(alembic_config, "head")
    first_version = current_version(engine)

    command.downgrade(alembic_config, "base")
    assert current_version(engine) is None

    command.upgrade(alembic_config, "head")
    assert first_version is not None
    assert current_version(engine) == first_version


def test_rls_is_on_for_alembic_version(engine: Engine, alembic_config: Config) -> None:
    command.upgrade(alembic_config, "head")

    assert rls_is_on(engine, "alembic_version") is True


def test_rls_is_on_for_the_change_log(engine: Engine, alembic_config: Config) -> None:
    command.upgrade(alembic_config, "head")

    assert rls_is_on(engine, "profile_changes") is True
