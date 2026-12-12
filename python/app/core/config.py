"""Settings are loaded from python/.env independently of the working directory."""

from functools import lru_cache
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

PYTHON_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=PYTHON_ROOT / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
        hide_input_in_errors=True,
    )

    app_env: Literal["development", "test", "production"] = "development"
    app_name: str = "SmartStock AI"
    backend_host: str = "127.0.0.1"
    backend_port: int = Field(default=8000, ge=1, le=65535)
    database_url: SecretStr | None = None
    redis_url: SecretStr = SecretStr("redis://127.0.0.1:6379/0")
    frontend_origins: list[str] = [
        "http://localhost:5173",
        "http://127.0.0.1:5173",
    ]
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    jwt_secret_key: SecretStr | None = None
    jwt_access_token_minutes: int = Field(default=30, ge=1, le=120)
    jwt_issuer: str = Field(default="smartstock-fastapi", min_length=1, max_length=150)
    jwt_audience: str = Field(default="smartstock-web", min_length=1, max_length=150)
    import_max_bytes: int = Field(default=50 * 1024 * 1024, ge=1024, le=50 * 1024 * 1024)
    import_max_rows: int = Field(default=5000, ge=1, le=10000)
    ml_favorita_path: Path = PYTHON_ROOT.parent.parent / "store-sales-time-series-forecasting.zip"
    ml_staging_dir: Path = PYTHON_ROOT.parent / "data/processed/benchmarks/favorita"
    ml_artifact_dir: Path = PYTHON_ROOT / "app/ml/artifacts"
    ml_job_timeout_seconds: int = Field(default=1800, ge=120, le=7200)
    ml_stale_after_seconds: int = Field(default=120, ge=60, le=1800)
    ml_heartbeat_seconds: int = Field(default=10, ge=2, le=30)
    ml_baseline_min_days: int = Field(default=30, ge=30, le=89)
    ml_xgboost_min_days: int = Field(default=90, ge=90, le=365)
    ml_release_max_source_age_days: int = Field(default=1, ge=1, le=7)
    ml_release_max_wape: float = Field(default=50.0, ge=0, le=100)
    ml_release_max_abs_bias_ratio: float = Field(default=0.25, ge=0, le=1)

    @field_validator("ml_favorita_path", "ml_staging_dir", "ml_artifact_dir")
    @classmethod
    def resolve_ml_paths(cls, value: Path) -> Path:
        return value.resolve() if value.is_absolute() else (PYTHON_ROOT / value).resolve()

    @field_validator("frontend_origins")
    @classmethod
    def validate_origins(cls, origins: list[str]) -> list[str]:
        for origin in origins:
            parsed = urlsplit(origin)
            if (
                parsed.scheme not in {"http", "https"}
                or not parsed.hostname
                or parsed.username
                or parsed.password
                or parsed.query
                or parsed.fragment
                or parsed.path not in {"", "/"}
                or "*" in origin
            ):
                raise ValueError("CORS origins must be explicit HTTP(S) origins")
        return [origin.rstrip("/") for origin in origins]


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
