from pathlib import Path

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# backend/.env, resolved from this file so the app works from any directory
ENV_FILE = Path(__file__).resolve().parents[2] / ".env"


class Settings(BaseSettings):
    # App
    APP_NAME: str
    APP_VERSION: str
    ENVIRONMENT: str
    DEBUG: bool

    # Server
    HOST: str
    PORT: int

    # Database: either a full DATABASE_URL (Neon / Supabase give you one)
    # or the individual POSTGRES_* parts for a local database.
    DATABASE_URL: str | None = None
    POSTGRES_USER: str | None = None
    POSTGRES_PASSWORD: str | None = None
    POSTGRES_HOST: str | None = None
    POSTGRES_PORT: int | None = None
    POSTGRES_DB: str | None = None
    DB_ECHO: bool = False

    # Auth (JWT). Generate with: python -c "import secrets; print(secrets.token_urlsafe(48))"
    JWT_SECRET_KEY: str = Field(min_length=32)
    JWT_ALGORITHM: str = "HS256"
    JWT_EXPIRE_MINUTES: int = 60

    # Job sources
    # Free key: https://developer.adzuna.com (personal job search is a permitted use)
    ADZUNA_APP_ID: str | None = None
    ADZUNA_APP_KEY: str | None = None
    HTTP_USER_AGENT: str = "AutoApplyAI/0.1 (personal job search)"
    HTTP_TIMEOUT_SECONDS: float = 20.0

    # Private file storage (resumes, trained models, embedding-model cache).
    # Never inside a public folder; ignored by git.
    STORAGE_DIR: Path = Path(__file__).resolve().parents[2] / "storage"
    MAX_RESUME_BYTES: int = 5 * 1024 * 1024

    # Matching
    EMBEDDING_MODEL: str = "sentence-transformers/all-MiniLM-L6-v2"

    # Scheduler
    DAILY_APPLY_LIMIT: int

    model_config = SettingsConfigDict(
        env_file=ENV_FILE,
        extra="ignore"
    )

    @model_validator(mode="after")
    def _check_database_config(self):
        parts = [self.POSTGRES_USER, self.POSTGRES_PASSWORD, self.POSTGRES_HOST,
                 self.POSTGRES_PORT, self.POSTGRES_DB]
        if not self.DATABASE_URL and any(p in (None, "") for p in parts):
            raise ValueError(
                "Set DATABASE_URL, or all of POSTGRES_USER/PASSWORD/HOST/PORT/DB"
            )
        return self


settings = Settings()
