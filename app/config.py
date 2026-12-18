"""Application settings loaded safely from environment variables."""

from pathlib import Path
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DB_PATH = PROJECT_ROOT / "data" / "leadpilot.db"


class Settings(BaseSettings):
    """Central configuration for LeadPilot AI.

    Reads values from `.env` if present; never hardcodes secrets.
    """

    model_config = SettingsConfigDict(
        env_file=str(PROJECT_ROOT / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "LeadPilot AI"
    app_version: str = "0.4.0-phase4"
    app_env: str = "development"
    log_level: str = "INFO"

    database_url: str = Field(
        default=f"sqlite:///{DEFAULT_DB_PATH.as_posix()}",
        description="SQLAlchemy database connection string.",
    )

    llm_provider: str = "mock"
    gemini_api_key: str = ""
    gemini_model: str = "gemini-3.5-flash-lite"
    prompt_version: str = "v2"
    input_usd_per_million: float | None = Field(None, ge=0)
    output_usd_per_million: float | None = Field(None, ge=0)
    llm_timeout_seconds: float = 20.0
    llm_max_retries: int = 3
    llm_retry_backoff_seconds: float = 0.5

    api_host: str = "127.0.0.1"
    api_port: int = 8000
    api_base_url: str = "http://127.0.0.1:8000"

    # Guardrails, Rate Limits & Follow-ups
    max_automated_messages_per_lead: int = 5
    max_proactive_followups_per_lead: int = 3
    followup_second_delay_hours: int = 24
    followup_final_delay_hours: int = 72
    low_confidence_threshold: float = 0.65

    # Delivery retry settings
    delivery_max_retries: int = 3
    delivery_retry_backoff_seconds: float = 0.1

    # Simulated Meeting Calendar Settings
    default_timezone: str = "Asia/Kolkata"
    meeting_duration_minutes: int = 30
    default_sales_rep: str = "Aarav Kulkarni (Solutions Consultant)"
    calendar_work_start_hour: int = 10
    calendar_work_end_hour: int = 18


settings = Settings()
