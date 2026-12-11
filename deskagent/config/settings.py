"""Typed application settings.

Non-secret settings come from environment variables (prefix ``DESKAGENT_``)
and an optional ``.env`` file. Secrets never live here; see
``deskagent.security.secrets``.
"""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from platformdirs import user_data_dir
from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from deskagent import APP_NAME


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="DESKAGENT_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    environment: Literal["development", "production", "test"] = "development"
    data_dir: Path | None = None
    workspace_dir: Path | None = None  # where the agent may create files
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    db_filename: str = "deskagent.db"
    keyring_service: str = APP_NAME

    task_log_retention_days: int = Field(default=30, ge=1)
    telegram_message_retention_days: int = Field(default=90, ge=1)
    audit_retention_days: int = Field(default=365, ge=30)

    @field_validator("data_dir", "workspace_dir", mode="before")
    @classmethod
    def _empty_means_default(cls, value: object) -> object:
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator("log_level", mode="before")
    @classmethod
    def _upper_level(cls, value: object) -> object:
        return value.upper() if isinstance(value, str) else value

    @property
    def resolved_data_dir(self) -> Path:
        if self.data_dir is not None:
            return Path(self.data_dir).expanduser().resolve()
        # Windows: %LOCALAPPDATA%\DeskAgent
        return Path(user_data_dir(APP_NAME, appauthor=False)).resolve()

    @property
    def resolved_workspace_dir(self) -> Path:
        if self.workspace_dir is not None:
            return Path(self.workspace_dir).expanduser().resolve()
        return (Path.home() / "Documents" / APP_NAME).resolve()

    @property
    def db_path(self) -> Path:
        return self.resolved_data_dir / self.db_filename

    @property
    def log_dir(self) -> Path:
        return self.resolved_data_dir / "logs"

    def ensure_directories(self) -> None:
        for path in (self.resolved_data_dir, self.log_dir):
            path.mkdir(parents=True, exist_ok=True)


def load_settings(env_file: str | Path | None = ".env", **overrides: object) -> Settings:
    """Load settings; ``overrides`` win over env vars and the .env file."""
    return Settings(_env_file=env_file, **overrides)  # type: ignore[call-arg]
