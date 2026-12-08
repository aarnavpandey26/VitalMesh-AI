from functools import lru_cache
from pathlib import Path
from typing import List

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


BACKEND_DIR = Path(__file__).resolve().parents[2]
ROOT_DIR = BACKEND_DIR.parent

ALLOWED_JWT_ALGORITHMS = {"HS256", "HS384", "HS512"}
_WEAK_SECRET_SUBSTRINGS = (
    "replace-with",
    "changeme",
    "dev-secret",
    "secret-key",
    "test-secret",
    "example",
    "password",
    "123456",
)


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
    access_token_expire_minutes: int = Field(default=120, ge=5, le=480)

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

    # Process-local rate limiting & request size limits
    rate_limit_enabled: bool = True
    rate_limit_auth_per_minute: int = Field(default=60, ge=5, le=1000)
    rate_limit_copilot_per_minute: int = Field(default=30, ge=3, le=500)
    rate_limit_expensive_per_minute: int = Field(default=45, ge=5, le=1000)
    rate_limit_destructive_per_minute: int = Field(default=15, ge=2, le=500)
    max_request_body_bytes: int = Field(default=1_048_576, ge=65_536, le=10_485_760)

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

    @field_validator("jwt_algorithm")
    @classmethod
    def validate_jwt_algorithm(cls, value: str) -> str:
        alg = value.strip().upper()
        if alg not in ALLOWED_JWT_ALGORITHMS:
            raise ValueError(
                f"Unsupported jwt_algorithm '{value}'. Allowed: {sorted(ALLOWED_JWT_ALGORITHMS)}"
            )
        return alg

    @model_validator(mode="after")
    def validate_production_security(self) -> "Settings":
        """Fail safely in production when secrets or CORS settings are insecure."""
        if self.environment.strip().lower() == "production":
            lowered = self.secret_key.lower()
            if len(self.secret_key) < 32:
                raise ValueError(
                    "Production configuration error: VITALMESH_SECRET_KEY must be at least 32 characters."
                )
            if len(set(self.secret_key)) < 12 or any(w in lowered for w in _WEAK_SECRET_SUBSTRINGS):
                raise ValueError(
                    "Production configuration error: VITALMESH_SECRET_KEY appears weak or uses a placeholder."
                )
            if "*" in self.cors_origin_list:
                raise ValueError(
                    "Production configuration error: wildcard '*' is not permitted in VITALMESH_CORS_ORIGINS."
                )
        return self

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
