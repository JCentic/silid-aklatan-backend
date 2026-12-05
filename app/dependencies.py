import uuid
from collections.abc import Callable, Iterator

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
from app.models.profile import Profile, Role
from app.schemas.auth import AuthenticatedUser
from app.services.deadlines import expire_old_pickups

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


def get_user_id(user: AuthenticatedUser) -> uuid.UUID:
    """Supabase user IDs are UUIDs. Anything else is not a token we accept."""
    try:
        return uuid.UUID(user.user_id)
    except ValueError:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired token",
            headers={"WWW-Authenticate": "Bearer"},
        ) from None


def get_existing_profile(
    user: AuthenticatedUser = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Profile | None:
    """The caller's profile, if there is one. Accounts that are not active are refused."""
    profile = db.get(Profile, get_user_id(user))
    if profile is not None and not profile.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="This account is not active"
        )
    return profile


def get_active_user(
    user: AuthenticatedUser = Depends(get_current_user),
    _profile: Profile | None = Depends(get_existing_profile),
) -> AuthenticatedUser:
    """A verified caller who is not turned off. A profile is not needed."""
    return user


def get_current_profile(profile: Profile | None = Depends(get_existing_profile)) -> Profile:
    """The caller's active profile."""
    if profile is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="No profile yet. Call GET /me first."
        )
    return profile


def require_role(*roles: Role) -> Callable[..., Profile]:
    """The shared role check. The role comes only from the profiles table."""

    def check_role(profile: Profile = Depends(get_current_profile)) -> Profile:
        if profile.role not in roles:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Not allowed")
        return profile

    return check_role


def expire_pickups(
    db: Session = Depends(get_db), settings: Settings = Depends(get_settings)
) -> None:
    """Free the copies of old pickups before a request reads or changes them.

    List it after the role check, so callers who are refused change nothing.
    """
    expire_old_pickups(db, settings.pickup_days)


# An admin can do everything a librarian can do.
require_staff = require_role(Role.LIBRARIAN, Role.ADMIN)
require_admin = require_role(Role.ADMIN)
