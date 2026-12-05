from functools import lru_cache
from pathlib import Path
from urllib.parse import urlparse

from pydantic import Field, SecretStr, ValidationError, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict, SettingsError

# The .env file next to the app folder, wherever the app is started from.
ENV_FILE = Path(__file__).resolve().parent.parent / ".env"

DATABASE_URL_PREFIX = "postgresql+psycopg://"


class Settings(BaseSettings):
    """All settings come from environment variables or the local .env file.

    Real environment variables win over the .env file.
    """

    model_config = SettingsConfigDict(env_file_encoding="utf-8", extra="ignore")

    # A JSON list, for example: ["http://localhost:3000"]
    allowed_origins: list[str]

    # SecretStr keeps the password out of printed settings.
    database_url: SecretStr

    # Supabase project URL, for example: https://your-project-ref.supabase.co
    supabase_url: str

    # How many days after handover a book is due. Staff may choose another day.
    borrow_days: int = Field(default=7, ge=1, le=30)

    # A record marked ready may be picked up until the end of this many days later.
    pickup_days: int = Field(default=2, ge=1, le=14)

    # The chatbot. Without the two Cloudflare settings, only the chatbot is off.
    cloudflare_account_id: str | None = None
    cloudflare_api_token: SecretStr | None = None
    ai_model: str = Field(default="@cf/meta/llama-3.3-70b-instruct-fp8-fast", min_length=1)
    # How many chatbot requests each student has in one day.
    chat_daily_limit: int = Field(default=5, ge=1, le=100)
    # AI calls for everyone in one day, to stay inside Cloudflare's free amount.
    chat_system_daily_limit: int = Field(default=50, ge=1, le=10_000)
    chat_per_minute: int = Field(default=3, ge=1, le=60)

    # Requests one signed-in account may send in a minute, to any endpoint.
    requests_per_minute: int = Field(default=120, ge=1, le=10_000)

    @field_validator("cloudflare_account_id", "cloudflare_api_token", mode="before")
    @classmethod
    def empty_means_missing(cls, value: object) -> object:
        if isinstance(value, str):
            return value.strip() or None
        return value

    @field_validator("allowed_origins")
    @classmethod
    def check_origins(cls, origins: list[str]) -> list[str]:
        for origin in origins:
            if "*" in origin:
                raise ValueError("list each address. '*' is not allowed")
            if origin.endswith("/"):
                raise ValueError("an address must not end with '/'")
        return origins

    @field_validator("database_url")
    @classmethod
    def check_database_url(cls, url: SecretStr) -> SecretStr:
        if not url.get_secret_value().startswith(DATABASE_URL_PREFIX):
            raise ValueError(f"must start with '{DATABASE_URL_PREFIX}'")
        return url

    @field_validator("supabase_url")
    @classmethod
    def check_supabase_url(cls, url: str) -> str:
        parsed = urlparse(url)
        if parsed.scheme != "https" or not parsed.netloc:
            raise ValueError("must be an 'https://' address")
        if url.endswith("/") or parsed.path or parsed.query or parsed.fragment:
            raise ValueError("must be the base project address with no path or trailing '/'")
        return url


def load_settings(env_file: Path | None = ENV_FILE) -> Settings:
    """Read the settings, or stop with a message that shows no setting values."""
    try:
        return Settings(_env_file=env_file)
    except ValidationError as error:
        problems = "; ".join(
            f"{str(item['loc'][0]).upper()}: {item['msg']}" for item in error.errors()
        )
        # "from None" hides the original error, which can include setting values.
        raise RuntimeError(f"Invalid settings. {problems}") from None
    except SettingsError as error:
        raise RuntimeError(f"Invalid settings. {error}") from None


@lru_cache
def get_settings() -> Settings:
    """The settings, read once and then reused."""
    return load_settings()
