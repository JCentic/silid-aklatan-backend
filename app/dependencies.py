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
from app.services.ai import Recommender, cloudflare_recommender
from app.services.deadlines import expire_old_pickups
from app.services.rate_limit import limiter

bearer_scheme = HTTPBearer(auto_error=False)


def get_db() -> Iterator[Session]:
    """One database session for each request. It is always closed afterwards.

    Nothing is saved unless the code calls commit().
    """
    with SessionLocal() as session:
        yield session


def enforce_rate_limit(key: tuple[str, str], limit: int, detail: str) -> None:
    wait = limiter.wait_seconds(key, limit)
    if wait:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=detail,
            headers={"Retry-After": str(wait)},
        )


def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    jwk_client: SigningKeyProvider = Depends(get_jwk_client),
    settings: Settings = Depends(get_settings),
) -> AuthenticatedUser:
    """Verify the Bearer token, limit how often the account calls, and return who it is."""
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Not authenticated",
            headers={"WWW-Authenticate": "Bearer"},
        )

    try:
        user = verify_access_token(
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

    # Counted only for a verified token, so nobody can use up another account's limit.
    enforce_rate_limit(
        ("all", user.user_id),
        settings.requests_per_minute,
        "Too many requests. Please wait a moment.",
    )
    return user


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


def get_recommender(settings: Settings = Depends(get_settings)) -> Recommender | None:
    """The AI call, or nothing when Cloudflare is not set up."""
    if settings.cloudflare_account_id is None or settings.cloudflare_api_token is None:
        return None
    return cloudflare_recommender(
        settings.cloudflare_account_id,
        settings.cloudflare_api_token.get_secret_value(),
        settings.ai_model,
    )


require_student = require_role(Role.STUDENT)


def limit_chat_messages(
    student: Profile = Depends(require_student), settings: Settings = Depends(get_settings)
) -> None:
    enforce_rate_limit(
        ("chat", str(student.id)),
        settings.chat_per_minute,
        "Too many chatbot messages. Please wait a moment.",
    )


# Each role has its own work (docs/plans/06-role-access-and-account-management.md).
# Librarians run the desk and the catalog. Admins manage accounts.
# Only librarians change books and borrow records.
require_librarian = require_role(Role.LIBRARIAN)
# Either kind of staff: for looking at desk records, finding accounts, and fixing student IDs.
require_staff = require_role(Role.LIBRARIAN, Role.ADMIN)
require_admin = require_role(Role.ADMIN)
