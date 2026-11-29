from pathlib import Path

from pydantic import ValidationError, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict, SettingsError

# The .env file next to the app folder, wherever the app is started from.
ENV_FILE = Path(__file__).resolve().parent.parent / ".env"


class Settings(BaseSettings):
    """All settings come from environment variables or the local .env file.

    Real environment variables win over the .env file.
    """

    model_config = SettingsConfigDict(env_file_encoding="utf-8", extra="ignore")

    # A JSON list, for example: ["http://localhost:3000"]
    allowed_origins: list[str]

    @field_validator("allowed_origins")
    @classmethod
    def check_origins(cls, origins: list[str]) -> list[str]:
        for origin in origins:
            if "*" in origin:
                raise ValueError("list each address. '*' is not allowed")
            if origin.endswith("/"):
                raise ValueError("an address must not end with '/'")
        return origins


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
