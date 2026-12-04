"""Authentication verification endpoints."""

from fastapi import APIRouter, Depends

from app.dependencies import get_active_user
from app.schemas.auth import AuthenticatedUser

router = APIRouter(prefix="/auth", tags=["auth"])


@router.get(
    "/me",
    response_model=AuthenticatedUser,
    responses={
        401: {"description": "Not authenticated or invalid token"},
        403: {"description": "Wrong email domain, or the account is not active"},
        503: {"description": "Authentication service unavailable"},
    },
)
def read_current_token_user(
    current_user: AuthenticatedUser = Depends(get_active_user),
) -> AuthenticatedUser:
    """Return the verified caller ID and email from the Supabase access token."""
    return current_user
