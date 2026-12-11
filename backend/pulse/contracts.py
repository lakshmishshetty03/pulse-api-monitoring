from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

Name = Annotated[str, Field(min_length=1, max_length=100)]
Severity = Literal["minor", "major", "critical"]
Outcome = Literal["pass", "slow", "fail", "unknown"]


class Input(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")


class Named(Input):
    name: Name


class BodyAssertion(Input):
    kind: Literal["contains", "json_equals"]
    key: str | None = Field(None, min_length=1, max_length=100)
    value: str | bool | float | None

    @model_validator(mode="after")
    def check_kind(self):
        if self.kind == "contains" and (not isinstance(self.value, str) or not self.value):
            raise ValueError("Substring assertions need nonempty text")
        if self.kind == "json_equals" and not self.key:
            raise ValueError("JSON equality requires a top-level key")
        if isinstance(self.value, str) and len(self.value) > 500:
            raise ValueError("Assertion text is limited to 500 characters")
        return self


class ProbeConfig(Input):
    method: Literal["GET", "HEAD"] = "GET"
    interval_s: Literal[60, 120, 300, 900] = 60
    timeout_ms: int = Field(5000, ge=1000, le=10000)
    expected_codes: list[Annotated[int, Field(ge=200, le=599)]] = Field(
        default_factory=lambda: [200],
        min_length=1,
        max_length=12,
    )
    slow_ms: int | None = Field(None, ge=1, le=10000)
    fail_threshold: int = Field(2, ge=1, le=5)
    recover_threshold: int = Field(2, ge=1, le=5)
    assertion: BodyAssertion | None = None
    headers: dict[str, str] = Field(default_factory=dict, max_length=2)

    @model_validator(mode="after")
    def validate_probe(self):
        if self.method == "HEAD" and self.assertion:
            raise ValueError("HEAD checks have no body to assert")
        if self.slow_ms is not None and self.slow_ms >= self.timeout_ms:
            raise ValueError("Latency threshold must be less than the timeout")
        normalized = {name.lower(): value for name, value in self.headers.items()}
        for name, value in normalized.items():
            if name not in {"accept", "accept-language"} or not value or len(value) > 100:
                raise ValueError("Only bounded Accept and Accept-Language headers are allowed")
            if any(not 32 <= ord(char) <= 126 for char in value):
                raise ValueError("Header values must contain printable ASCII only")
        self.headers = normalized
        self.expected_codes = sorted(set(self.expected_codes))
        return self


class MonitorInput(ProbeConfig):
    name: Name
    project_id: UUID
    target_key: str = Field(min_length=1, max_length=40)


class MonitorPatch(Input):
    version: int = Field(ge=1)
    name: Name | None = None
    target_key: str | None = Field(None, min_length=1, max_length=40)
    method: Literal["GET", "HEAD"] | None = None
    interval_s: Literal[60, 120, 300, 900] | None = None
    timeout_ms: int | None = Field(None, ge=1000, le=10000)
    expected_codes: list[int] | None = Field(None, min_length=1, max_length=12)
    slow_ms: int | None = Field(None, ge=1, le=10000)
    fail_threshold: int | None = Field(None, ge=1, le=5)
    recover_threshold: int | None = Field(None, ge=1, le=5)
    assertion: BodyAssertion | None = None
    headers: dict[str, str] | None = None


class Pause(Input):
    paused: bool


class SeverityInput(Input):
    severity: Severity


class Monitor(ProbeConfig):
    id: UUID
    project_id: UUID
    workspace_id: UUID
    name: str
    target_key: str
    config_version: int
    health: str
    status: str
    phase_at: datetime
    next_due_at: datetime
    last_evaluated_slot: datetime | None
    created_at: datetime
    paused_at: datetime | None
    archived_at: datetime | None
    latest_latency_ms: int | None


class WindowInput(Input):
    monitor_id: UUID
    starts_at: AwareDatetime
    ends_at: AwareDatetime
    reason: str = Field(min_length=1, max_length=240)

    @model_validator(mode="after")
    def check_range(self):
        if self.ends_at <= self.starts_at:
            raise ValueError("Maintenance must end after it starts")
        if (self.ends_at - self.starts_at).days > 30:
            raise ValueError("Maintenance cannot exceed 31 days")
        return self


class WindowPatch(Input):
    starts_at: AwareDatetime | None = None
    ends_at: AwareDatetime | None = None
    reason: str | None = Field(None, min_length=1, max_length=240)
