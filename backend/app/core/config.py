from functools import lru_cache
from pathlib import Path
from typing import List

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


BACKEND_DIR = Path(__file__).resolve().parents[2]
ROOT_DIR = BACKEND_DIR.parent


class Settings(BaseSettings):
    """Application settings loaded from environment variables."""

    model_config = SettingsConfigDict(
        env_file=(str(ROOT_DIR / ".env"), str(BACKEND_DIR / ".env")),
        env_file_encoding="utf-8",
        env_prefix="VITALMESH_",
        extra="ignore",
    )

    app_name: str = "VitalMesh AI"
    app_version: str = "0.1.0-foundation"
    environment: str = "development"
    enable_demo_mode: bool = True
    api_prefix: str = "/api/v1"

    # Security — must be provided via environment variable
    secret_key: str = Field(..., min_length=16)
    jwt_algorithm: str = "HS256"
    access_token_expire_minutes: int = 480

    # Database
    database_url: str = f"sqlite:///{(BACKEND_DIR / 'data' / 'vitalmesh.db').as_posix()}"
    seed_on_startup: bool = True
    seed_random_seed: int = 20260401

    # CORS
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"

    # Gemini AI Copilot (backend-only — never exposed to frontend)
    gemini_api_key: str | None = None
    gemini_model: str = "gemini-2.5-flash"
    gemini_timeout_seconds: float = 20.0

    @field_validator("database_url")
    @classmethod
    def resolve_relative_sqlite_url(cls, value: str) -> str:
        """Resolve relative sqlite:///./... URLs consistently against backend/."""
        if value.startswith("sqlite:///./"):
            relative_path = value.removeprefix("sqlite:///./")
            resolved = (BACKEND_DIR / relative_path).resolve()
            resolved.parent.mkdir(parents=True, exist_ok=True)
            return f"sqlite:///{resolved.as_posix()}"
        if value.startswith("sqlite:///") and not value.endswith(":memory:"):
            db_path = Path(value.removeprefix("sqlite:///"))
            db_path.parent.mkdir(parents=True, exist_ok=True)
        return value

    @property
    def cors_origin_list(self) -> List[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]

    @property
    def is_demo_mode_active(self) -> bool:
        """Demo account switching and reset are isolated to non-production environments."""
        return self.enable_demo_mode and self.environment.strip().lower() != "production"


@lru_cache
def get_settings() -> Settings:
    return Settings()
