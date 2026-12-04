from collections.abc import Iterator

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.auth import (
    AuthServiceUnavailableError,
    ForbiddenEmailError,
    InvalidTokenError,
    SigningKeyProvider,
    get_jwk_client,
    verify_access_token,
)
from app.config import Settings, get_settings
from app.database import SessionLocal
from app.schemas.auth import AuthenticatedUser

bearer_scheme = HTTPBearer(auto_error=False)


def get_db() -> Iterator[Session]:
    """One database session for each request. It is always closed afterwards.

    Nothing is saved unless the code calls commit().
    """
    with SessionLocal() as session:
        yield session


def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    jwk_client: SigningKeyProvider = Depends(get_jwk_client),
    settings: Settings = Depends(get_settings),
) -> AuthenticatedUser:
    """Verify the Bearer token and return the caller's identity."""
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Not authenticated",
            headers={"WWW-Authenticate": "Bearer"},
        )

    try:
        return verify_access_token(
            token=credentials.credentials,
            jwk_client=jwk_client,
            supabase_url=settings.supabase_url,
        )
    except InvalidTokenError as error:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=str(error),
            headers={"WWW-Authenticate": "Bearer"},
        ) from None
    except ForbiddenEmailError as error:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=str(error),
        ) from None
    except AuthServiceUnavailableError as error:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(error),
        ) from None
