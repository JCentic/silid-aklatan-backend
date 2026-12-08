from logging.config import fileConfig

from sqlalchemy import create_engine, pool

from alembic import context
from app.config import get_settings
from app.database import Base
from app.models import book, chat, profile, profile_change, transaction  # noqa: F401

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name, disable_existing_loggers=False)

# Lets autogenerate compare the models with the database.
# Import each new model module here, or autogenerate will not see it.
target_metadata = Base.metadata


def database_url() -> str:
    # The tests pass their own address. Otherwise use DATABASE_URL.
    return config.attributes.get("database_url") or (
        get_settings().database_url.get_secret_value()
    )


def run_migrations_offline() -> None:
    """Print the SQL without connecting to a database."""
    context.configure(
        url=database_url(),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )

    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """Apply the migrations to the database."""
    engine = create_engine(database_url(), poolclass=pool.NullPool, hide_parameters=True)

    with engine.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata)

        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
