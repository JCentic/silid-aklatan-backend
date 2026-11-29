"""Health checks. They are public, so they return only a status."""

import logging

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.dependencies import get_db

logger = logging.getLogger("app.health")

router = APIRouter(tags=["health"])


@router.get("/health")
def server_health() -> dict[str, str]:
    """The server is running. This does not use the database."""
    return {"status": "ok"}


@router.get("/health/db", responses={503: {"description": "Database unavailable"}})
def database_health(db: Session = Depends(get_db)) -> dict[str, str]:
    """The database can answer a very small query."""
    try:
        db.execute(text("SELECT 1"))
    except SQLAlchemyError as error:
        # Only the error type. The text can hold the database address.
        logger.warning("Database health check failed: %s", type(error).__name__)
        raise HTTPException(status_code=503, detail="Database unavailable") from None
    return {"status": "ok"}
