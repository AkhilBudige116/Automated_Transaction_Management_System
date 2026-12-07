"""Application settings, loaded from environment variables (see ../.env.example)."""
from functools import lru_cache
from pathlib import Path

from pydantic import SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

_PLACEHOLDER_PREFIXES = ("replace", "change-me", "changeme")


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=(".env", "../.env"), extra="ignore", case_sensitive=False)

    app_env: str = "development"  # development | production | test
    secret_key: SecretStr  # required; >= 32 chars
    database_url: str  # required, e.g. postgresql+psycopg://user:pass@host:5432/db
    cors_origins: str = "http://localhost:5173"
    frontend_url: str = "http://localhost:5173"
    run_migrations_on_start: bool = False

    # Auth
    access_token_minutes: int = 30
    refresh_token_days: int = 14
    allow_open_registration: bool = False
    max_failed_logins: int = 5
    lockout_minutes: int = 15
    password_reset_minutes: int = 60
    invite_days: int = 7

    # Defaults
    default_timezone: str = "Asia/Kolkata"
    default_currency: str = "INR"

    # Storage
    storage_backend: str = "local"  # local | s3
    storage_local_dir: str = "./data/evidence"
    s3_bucket: str = ""
    s3_endpoint_url: str = ""
    s3_region: str = "ap-south-1"
    s3_access_key_id: SecretStr = SecretStr("")
    s3_secret_access_key: SecretStr = SecretStr("")
    signed_url_ttl_seconds: int = 300

    # Uploads
    max_upload_mb: int = 10
    max_pdf_pages: int = 10
    max_image_pixels: int = 40_000_000
    clamav_enabled: bool = False
    clamav_host: str = "localhost"
    clamav_port: int = 3310

    # OCR / AI
    ocr_provider: str = "tesseract"
    tesseract_cmd: str = ""
    ocr_languages: str = "eng"
    ocr_dpi: int = 200
    ai_provider: str = "rules"  # rules | anthropic | openai
    anthropic_api_key: SecretStr = SecretStr("")
    anthropic_model: str = "claude-haiku-5-5"
    openai_api_key: SecretStr = SecretStr("")
    openai_base_url: str = "https://api.openai.com/v1"
    openai_model: str = ""
    ai_timeout_seconds: int = 30
    date_order: str = "DMY"  # how ambiguous 02/11/2026 is read: DMY | MDY
    confidence_high: float = 0.85
    confidence_low: float = 0.5

    # Jobs
    worker_inline: bool = True  # run a worker thread inside the API process
    job_max_attempts: int = 3
    job_poll_seconds: float = 2.0
    job_stuck_minutes: int = 10

    # Email
    email_backend: str = "console"  # console | smtp
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: SecretStr = SecretStr("")
    smtp_starttls: bool = True
    smtp_from: str = "no-reply@localhost"

    # Rate limiting (in-process; use a gateway/Redis limiter for multi-instance deployments)
    rate_limit_enabled: bool = True
    rate_limit_login_per_minute: int = 10
    rate_limit_upload_per_minute: int = 30
    rate_limit_heavy_per_minute: int = 20

    @field_validator("secret_key")
    @classmethod
    def _check_secret(cls, v: SecretStr) -> SecretStr:
        raw = v.get_secret_value()
        if len(raw) < 32 or raw.lower().startswith(_PLACEHOLDER_PREFIXES):
            raise ValueError(
                "SECRET_KEY must be set to a random value of at least 32 characters. Generate one with: "
                "python -c \"import secrets; print(secrets.token_urlsafe(48))\""
            )
        return v

    @model_validator(mode="after")
    def _check_prod(self) -> "Settings":
        if self.app_env == "production":
            if self.ai_provider == "anthropic" and not self.anthropic_api_key.get_secret_value():
                raise ValueError("AI_PROVIDER=anthropic requires ANTHROPIC_API_KEY")
            if self.ai_provider == "openai" and not self.openai_api_key.get_secret_value():
                raise ValueError("AI_PROVIDER=openai requires OPENAI_API_KEY")
        return self

    @property
    def is_production(self) -> bool:
        return self.app_env == "production"

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def max_upload_bytes(self) -> int:
        return self.max_upload_mb * 1024 * 1024

    @property
    def storage_path(self) -> Path:
        return Path(self.storage_local_dir).resolve()


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]
