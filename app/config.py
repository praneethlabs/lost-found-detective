"""Application configuration loaded exclusively from environment variables."""

from functools import lru_cache

from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Typed runtime settings with safe defaults and zero hardcoded secrets."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # AI & Secret Manager settings
    gemini_api_key: str = Field(default="", alias="GEMINI_API_KEY")
    gemini_api_key_secret_name: str = Field(default="", alias="GEMINI_API_KEY_SECRET_NAME")
    gemini_vision_model: str = Field(default="gemini-2.5-flash", alias="GEMINI_VISION_MODEL")
    gemini_embedding_model: str = Field(
        default="text-embedding-004", alias="GEMINI_EMBEDDING_MODEL"
    )
    gemini_timeout_seconds: float = Field(default=20.0, alias="GEMINI_TIMEOUT_SECONDS")

    # Storage settings
    use_firestore: bool = Field(default=False, alias="USE_FIRESTORE")
    google_cloud_project: str = Field(default="", alias="GOOGLE_CLOUD_PROJECT")
    firestore_collection_prefix: str = Field(default="lfd_", alias="FIRESTORE_COLLECTION_PREFIX")
    gcs_bucket_name: str = Field(
        default="",
        validation_alias=AliasChoices("GCS_BUCKET", "GCS_BUCKET_NAME"),
    )
    local_upload_dir: str = Field(default="uploads", alias="LOCAL_UPLOAD_DIR")

    # Runtime, startup, & security settings
    app_env: str = Field(default="development", alias="APP_ENV")
    port: int = Field(default=8080, alias="PORT")
    auto_seed_on_startup: bool = Field(default=True, alias="AUTO_SEED_ON_STARTUP")
    rate_limit_requests: int = Field(default=120, alias="RATE_LIMIT_REQUESTS")
    rate_limit_window_seconds: int = Field(default=60, alias="RATE_LIMIT_WINDOW_SECONDS")
    max_upload_bytes: int = Field(default=5 * 1024 * 1024, alias="MAX_UPLOAD_BYTES")

    # Agent workflow thresholds
    match_threshold: float = Field(default=60.0, alias="MATCH_THRESHOLD")
    max_verification_attempts: int = Field(default=3, alias="MAX_VERIFICATION_ATTEMPTS")
    max_time_window_days: int = Field(default=90, alias="MAX_TIME_WINDOW_DAYS")


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached Settings instance."""
    return Settings()
