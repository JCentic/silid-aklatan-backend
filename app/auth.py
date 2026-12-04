"""Supabase JWT verification and school email domain checks."""

import logging
from functools import lru_cache
from typing import Protocol

import jwt
from jwt import PyJWK, PyJWKClient
from jwt.exceptions import PyJWKClientConnectionError, PyJWKClientError, PyJWKSetError, PyJWTError

from app.config import get_settings
from app.schemas.auth import AuthenticatedUser

logger = logging.getLogger("app.auth")

ALLOWED_EMAIL_DOMAIN = "dnsc.edu.ph"
ALLOWED_JWT_ALGORITHMS = ("ES256", "RS256")
EXPECTED_AUDIENCE = "authenticated"

# Supabase Edge caches jwks.json for 10 minutes; keep app cache shorter.
JWKS_CACHE_SECONDS = 300
JWKS_TIMEOUT_SECONDS = 5
MAX_NAME_LENGTH = 200


class SigningKeyProvider(Protocol):
    """Lookup interface for retrieving the public key matching a JWT's kid."""

    def get_signing_key_from_jwt(self, token: str | bytes) -> PyJWK: ...


class InvalidTokenError(Exception):
    """Raised when a bearer token is missing, malformed, expired, or untrusted."""


class ForbiddenEmailError(Exception):
    """Raised when a verified token does not belong to an exact @dnsc.edu.ph account."""


class AuthServiceUnavailableError(Exception):
    """Raised when Supabase's JWKS endpoint cannot be reached."""


def is_allowed_school_email(email: str) -> bool:
    """Return True only for non-empty emails ending in exact @dnsc.edu.ph (no subdomains)."""
    if not email or any(ch.isspace() for ch in email):
        return False
    local, sep, domain = email.partition("@")
    if sep != "@" or not local or "@" in domain:
        return False
    return domain.lower() == ALLOWED_EMAIL_DOMAIN


def create_jwk_client(supabase_url: str) -> PyJWKClient:
    """Create a caching JWKS client for a Supabase project."""
    jwks_url = f"{supabase_url}/auth/v1/.well-known/jwks.json"
    return PyJWKClient(
        jwks_url,
        cache_jwk_set=True,
        lifespan=JWKS_CACHE_SECONDS,
        timeout=JWKS_TIMEOUT_SECONDS,
    )


@lru_cache
def _cached_jwk_client(supabase_url: str) -> PyJWKClient:
    return create_jwk_client(supabase_url)


def get_jwk_client() -> SigningKeyProvider:
    """FastAPI dependency returning the cached Supabase JWKS client."""
    return _cached_jwk_client(get_settings().supabase_url)


def read_display_name(payload: dict) -> str | None:
    """The name from the token. The user may be able to edit it, so never trust it."""
    metadata = payload.get("user_metadata")
    name = metadata.get("full_name") if isinstance(metadata, dict) else None
    if not isinstance(name, str):
        return None
    # PostgreSQL cannot save the zero character.
    return name.replace("\x00", "").strip()[:MAX_NAME_LENGTH] or None


def verify_access_token(
    token: str,
    jwk_client: SigningKeyProvider,
    supabase_url: str,
) -> AuthenticatedUser:
    """Verify a Supabase JWT and enforce the exact @dnsc.edu.ph email rule."""
    try:
        header = jwt.get_unverified_header(token)
    except PyJWTError:
        raise InvalidTokenError("Invalid or expired token") from None

    alg = header.get("alg")
    if not isinstance(alg, str) or alg not in ALLOWED_JWT_ALGORITHMS:
        raise InvalidTokenError("Invalid or expired token")

    try:
        signing_key = jwk_client.get_signing_key_from_jwt(token)
    except PyJWKClientConnectionError as error:
        # Log only the exception type; never log the JWKS URL or token.
        logger.warning("JWKS lookup failed: %s", type(error).__name__)
        raise AuthServiceUnavailableError("Authentication service unavailable") from None
    except (PyJWKClientError, PyJWKSetError, PyJWTError):
        raise InvalidTokenError("Invalid or expired token") from None

    issuer = f"{supabase_url}/auth/v1"
    try:
        payload = jwt.decode(
            token,
            signing_key.key,
            algorithms=[alg],
            issuer=issuer,
            audience=EXPECTED_AUDIENCE,
            options={"require": ["exp", "iss", "aud", "sub"]},
        )
    except PyJWTError:
        raise InvalidTokenError("Invalid or expired token") from None

    user_id = payload.get("sub")
    if not isinstance(user_id, str) or not user_id.strip():
        raise InvalidTokenError("Invalid or expired token")

    email = payload.get("email")
    if not isinstance(email, str) or not is_allowed_school_email(email):
        raise ForbiddenEmailError("A @dnsc.edu.ph email address is required")

    return AuthenticatedUser(user_id=user_id, email=email, name=read_display_name(payload))
