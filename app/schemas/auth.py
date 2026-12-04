from pydantic import BaseModel, Field


class AuthenticatedUser(BaseModel):
    """Identity extracted from a verified Supabase login token."""

    user_id: str
    email: str
    # The Google name, for display only. It is left out of responses.
    name: str | None = Field(default=None, exclude=True)
