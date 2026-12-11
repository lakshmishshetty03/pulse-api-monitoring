from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel

from .contracts import Monitor, Outcome, Severity


class CursorPage[T](BaseModel):
    items: list[T]
    next_cursor: str | None


class WorkspaceOutput(BaseModel):
    id: UUID
    name: str
    revision: int
    created_at: datetime
    archived_at: datetime | None
    role: Literal["owner", "admin", "viewer"] | None = None


class ProjectOutput(BaseModel):
    id: UUID
    name: str
    workspace_id: UUID
    created_at: datetime
    archived_at: datetime | None


class MemberOutput(BaseModel):
    user_id: UUID
    role: Literal["owner", "admin", "viewer"]
    created_at: datetime
    email: str | None = None
    display_name: str | None = None


class InvitationOutput(BaseModel):
    id: UUID
    expires_at: datetime
    invite_link: str


class CheckOutput(BaseModel):
    monitor_id: UUID
    scheduled_at: datetime
    started_at: datetime
    finished_at: datetime
    config_version: int
    outcome: Outcome
    reason: str
    status_code: int | None
    latency_ms: int | None
    duration_ms: int
    omitted_slots: int
    maintenance: bool


class IncidentOutput(BaseModel):
    id: UUID
    monitor_id: UUID
    monitor_name: str | None = None
    severity: Severity
    first_failure_at: datetime
    opened_at: datetime
    first_recovery_at: datetime | None
    resolved_at: datetime | None
    resolution_reason: str | None
    acknowledged_at: datetime | None
    acknowledged_by: UUID | None


class EventOutput(BaseModel):
    kind: str
    occurred_at: datetime
    details: dict[str, Any]
    actor_id: UUID | None = None


class WorkerOutput(BaseModel):
    seen_at: datetime
    canary_ok: bool


class DashboardOutput(BaseModel):
    counts: dict[str, int]
    monitors: list[Monitor]
    recent_incidents: list[IncidentOutput]
    revision: int
    observed_at: datetime
    worker: WorkerOutput | None


class AnalyticsSummary(BaseModel):
    availability: float | None
    coverage: float | None
    up_s: float
    down_s: float
    unknown_s: float
    excluded_s: float
    check_count: int
    unknown_checks: int
    failed_checks: int
    timeouts: int
    error_rate: float | None
    latency_count: int
    average_ms: float | None
    p50_ms: float | None
    p95_ms: float | None
    p99_ms: float | None


class AnalyticsBucket(AnalyticsSummary):
    start: datetime
    end: datetime


class IncidentMetrics(BaseModel):
    mttr_s: float | None
    mttr_sample_count: int
    mtbf_s: float | None
    mtbf_sample_count: int
    open_incident_count: int


class AvailabilityObjective(BaseModel):
    target_pct: float
    state: Literal["met", "missed", "insufficient_coverage"]


class AnalyticsOutput(BaseModel):
    start: datetime
    end: datetime
    bucket_minutes: int
    buckets: list[AnalyticsBucket]
    summary: AnalyticsSummary
    incidents: IncidentMetrics
    availability_objective: AvailabilityObjective | None


class WindowOutput(BaseModel):
    id: UUID
    monitor_id: UUID
    monitor_name: str | None = None
    starts_at: datetime
    ends_at: datetime
    reason: str
    cancelled_at: datetime | None


class PublicObservation(BaseModel):
    scheduled_at: datetime
    latency_ms: int | None
    outcome: Outcome
    status_code: int | None
    reason: str


class PublicComponent(BaseModel):
    name: str
    status: str
    last_observed_at: datetime | None
    latency_ms: int | None = None
    interval_s: int | None = None
    checks: list[PublicObservation] | None = None


class PublicIncident(BaseModel):
    name: str
    opened_at: datetime
    first_failure_at: datetime
    first_recovery_at: datetime | None
    resolved_at: datetime | None
    severity: Severity
    resolution_reason: str | None
    timeline: list[EventOutput] | None = None


class PublicStatus(BaseModel):
    title: str
    description: str
    accent: str
    components: list[PublicComponent]
    incidents: list[PublicIncident]
    observed_at: datetime | None


class PublicDemo(PublicStatus):
    mode: Literal["live"]
    sampled_at: datetime


class StatusComponent(BaseModel):
    monitor_id: UUID
    display_name: str


class StatusPageOutput(BaseModel):
    id: UUID
    slug: str
    title: str
    description: str
    accent: str
    published_at: datetime | None
    created_at: datetime
    components: list[StatusComponent] | None = None


class ChannelOutput(BaseModel):
    id: UUID
    kind: Literal["in_app", "mailpit"]
    label: str
    enabled: bool
    on_open: bool
    on_recover: bool
    created_at: datetime


class DeliveryOutput(BaseModel):
    id: UUID
    event_id: UUID
    channel_id: UUID
    state: Literal["queued", "sent", "failed", "suppressed"]
    attempt_count: int
    sent_at: datetime | None
    read_at: datetime | None
    created_at: datetime
    kind: str | None = None
    incident_id: UUID | None = None


class AttemptOutput(BaseModel):
    attempt_no: int
    attempted_at: datetime
    result: str
    error_code: str | None


class DeliveryDetails(BaseModel):
    delivery: DeliveryOutput
    attempts: list[AttemptOutput]
