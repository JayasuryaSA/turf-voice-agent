"""One Settings object, loaded once at import. Nothing else reads os.environ."""

from pathlib import Path
from typing import Literal

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

_ENV_FILE = Path(__file__).resolve().parents[2] / ".env"


class Settings(BaseSettings):
    # Real environment variables win over .env, so a server can override the file.
    # extra="ignore": .env lists keys for later days that have no field yet.
    model_config = SettingsConfigDict(env_file=_ENV_FILE, env_file_encoding="utf-8", extra="ignore")

    app_env: Literal["dev", "prod"] = "dev"
    app_log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    # No default on purpose: a missing database URL must stop the app at startup.
    # SecretStr keeps the password out of logs and tracebacks.
    app_database_url: SecretStr


settings = Settings()
