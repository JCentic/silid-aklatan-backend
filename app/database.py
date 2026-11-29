from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, sessionmaker

from app.config import get_settings

# How long to wait for a connection before giving up. A name with several
# addresses, such as localhost, can use this time once for each address.
CONNECT_TIMEOUT_SECONDS = 5

# Creating the engine does not connect yet. It connects on the first query.
# hide_parameters keeps query values, such as emails, out of logs and errors.
engine = create_engine(
    get_settings().database_url.get_secret_value(),
    connect_args={"connect_timeout": CONNECT_TIMEOUT_SECONDS},
    hide_parameters=True,
)

SessionLocal = sessionmaker(bind=engine)


class Base(DeclarativeBase):
    """Every table model uses this class."""
