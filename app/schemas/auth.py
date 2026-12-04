from pydantic import BaseModel


class AuthenticatedUser(BaseModel):
    """Identity extracted from a verified Supabase login token."""

    user_id: str
    email: str
