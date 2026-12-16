"""Application settings, read from environment variables (and a local .env file).

Secrets (database URLs) never live in source control: locally they come from
.env (git-ignored); in the sandbox they are set as the host's secret env vars.
"""

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # The app's runtime connection. On Neon: the POOLED endpoint (-pooler host).
    database_url: str
    log_level: str = "INFO"
    db_pool_min_size: int = 1
    db_pool_max_size: int = 10
    # Seconds a request waits for a DB connection before failing fast with 503.
    db_pool_timeout: float = 5.0
    migrations_dir: Path = PROJECT_ROOT / "migrations"


@lru_cache
def get_settings() -> Settings:
    return Settings()
