from functools import cached_property
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

FIXTURES = {
    "healthy": "healthy",
    "cycle": "cycle",
    "not_found": "not-found",
    "error": "error",
    "unavailable": "unavailable",
    "slow": "slow",
    "timeout": "timeout",
    "intermittent": "intermittent",
    "invalid": "invalid",
    "recovered": "recovered",
}


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="PULSE_",
        env_file=(Path(__file__).resolve().parents[2] / ".env", ".env"),
        extra="ignore",
    )

    mode: Literal["local", "demo"] = "local"
    database_url: str = "postgresql+psycopg://pulse:pulse_local@127.0.0.1:54329/pulse"
    secret: SecretStr = SecretStr("")
    origin: str = "http://localhost:5173"
    fixture_origin: str = "http://127.0.0.1:8001"
    serve_fixture: bool = False
    frontend_dir: Path | None = None
    worker_slots: int = Field(16, ge=1, le=64)
    host_slots: int = Field(4, ge=1, le=16)
    pool_size: int = Field(10, ge=1, le=16)
    retention_days: int = Field(30, ge=1, le=30)
    demo_slug: str = "pulse-demo"
    mailpit_enabled: bool = False
    mailpit_host: str = "127.0.0.1"
    mailpit_port: int = Field(1025, ge=1, le=65535)

    @model_validator(mode="after")
    def validate_origins(self):
        for field in ("origin", "fixture_origin"):
            value = getattr(self, field).rstrip("/")
            parsed = urlsplit(value)
            if (
                parsed.scheme not in {"https", "http"}
                or not parsed.hostname
                or parsed.username
                or parsed.password
                or parsed.path
                or parsed.query
                or parsed.fragment
            ):
                raise ValueError(f"{field} must be an HTTP(S) origin")
            if self.mode == "demo" and parsed.scheme != "https":
                raise ValueError("Hosted demo origins must use HTTPS")
            setattr(self, field, value)
        if self.mode == "demo" and (self.origin != self.fixture_origin or self.mailpit_enabled):
            raise ValueError("Hosted demo requires its own fixture origin and disables SMTP")
        return self

    @cached_property
    def secure_cookies(self):
        return self.origin.startswith("https://")

    def target(self, key: str) -> str:
        return f"{self.fixture_origin}/_fixture/{FIXTURES[key]}"
