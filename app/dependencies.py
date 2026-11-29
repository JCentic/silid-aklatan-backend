from collections.abc import Iterator

from sqlalchemy.orm import Session

from app.database import SessionLocal


def get_db() -> Iterator[Session]:
    """One database session for each request. It is always closed afterwards.

    Nothing is saved unless the code calls commit().
    """
    with SessionLocal() as session:
        yield session
