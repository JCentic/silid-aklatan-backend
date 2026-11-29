from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, sessionmaker

from app.config import get_settings

# How long to wait for a connection before giving up. A name with several
# addresses, such as localhost, can use this time once for each address.
CONNECT_TIMEOUT_SECONDS = 5

# Kept small, because Supabase's session pooler limits the connections.
# At most POOL_SIZE + MAX_OVERFLOW are open at once.
POOL_SIZE = 3
MAX_OVERFLOW = 2

# Creating the engine does not connect yet. It connects on the first query.
# hide_parameters keeps query values, such as emails, out of logs and errors.
engine = create_engine(
    get_settings().database_url.get_secret_value(),
    connect_args={"connect_timeout": CONNECT_TIMEOUT_SECONDS},
    hide_parameters=True,
    pool_size=POOL_SIZE,
    max_overflow=MAX_OVERFLOW,
    # Test each connection before use. An idle server can hold a dead one.
    pool_pre_ping=True,
)

SessionLocal = sessionmaker(bind=engine)


class Base(DeclarativeBase):
    """Every table model uses this class."""
