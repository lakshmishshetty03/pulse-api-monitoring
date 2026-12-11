from sqlalchemy import (
    ARRAY,
    BigInteger,
    Boolean,
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    LargeBinary,
    MetaData,
    SmallInteger,
    Table,
    Text,
    UniqueConstraint,
    Uuid,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB

metadata = MetaData(
    naming_convention={
        "ix": "ix_%(table_name)s_%(column_0_name)s",
        "uq": "uq_%(table_name)s_%(column_0_name)s",
        "ck": "ck_%(table_name)s_%(constraint_name)s",
        "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
        "pk": "pk_%(table_name)s",
    }
)


def id_column():
    return Column("id", Uuid, primary_key=True)


def timestamp(name, *, nullable=False, default=None):
    return Column(name, DateTime(timezone=True), nullable=nullable, server_default=default)


def created():
    return timestamp("created_at", default=func.now())


def optional_time(name):
    return timestamp(name, nullable=True)


def tenant():
    return Column("workspace_id", Uuid, ForeignKey("workspaces.id"), nullable=False)


def scoped_fk(column, parent):
    return ForeignKeyConstraint(
        ["workspace_id", column], [f"{parent}.workspace_id", f"{parent}.id"]
    )


def scoped_unique():
    return UniqueConstraint("workspace_id", "id")


users = Table(
    "users",
    metadata,
    id_column(),
    Column("email", Text, nullable=False, unique=True),
    Column("display_name", Text, nullable=False),
    Column("password_hash", Text, nullable=False),
    created(),
    optional_time("disabled_at"),
)
sessions = Table(
    "refresh_sessions",
    metadata,
    id_column(),
    Column("user_id", Uuid, ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
    Column("family_id", Uuid, nullable=False, index=True),
    Column("token_digest", LargeBinary, nullable=False, unique=True),
    created(),
    timestamp("expires_at"),
    optional_time("used_at"),
    optional_time("revoked_at"),
    CheckConstraint("expires_at > created_at", name="expiry"),
)
Index("ix_sessions_user_expiry", sessions.c.user_id, sessions.c.expires_at)
workspaces = Table(
    "workspaces",
    metadata,
    id_column(),
    Column("name", Text, nullable=False),
    Column("revision", BigInteger, nullable=False, server_default="0"),
    created(),
    optional_time("archived_at"),
)
members = Table(
    "workspace_memberships",
    metadata,
    Column("workspace_id", Uuid, ForeignKey("workspaces.id"), primary_key=True),
    Column("user_id", Uuid, ForeignKey("users.id"), primary_key=True, index=True),
    Column("role", Text, nullable=False),
    created(),
    CheckConstraint("role in ('owner','admin','viewer')", name="role"),
)
invites = Table(
    "workspace_invitations",
    metadata,
    id_column(),
    tenant(),
    Column("email", Text, nullable=False),
    Column("role", Text, nullable=False),
    Column("token_digest", LargeBinary, nullable=False, unique=True),
    created(),
    timestamp("expires_at"),
    optional_time("used_at"),
    optional_time("revoked_at"),
    CheckConstraint("role in ('admin','viewer') and expires_at > created_at", name="role_expiry"),
)
projects = Table(
    "projects",
    metadata,
    id_column(),
    tenant(),
    scoped_unique(),
    Column("name", Text, nullable=False),
    created(),
    optional_time("archived_at"),
)
Index(
    "uq_project_active_name",
    projects.c.workspace_id,
    projects.c.name,
    unique=True,
    postgresql_where=projects.c.archived_at.is_(None),
)
Index("ix_projects_workspace_page", projects.c.workspace_id, projects.c.created_at, projects.c.id)
monitors = Table(
    "monitors",
    metadata,
    id_column(),
    tenant(),
    scoped_unique(),
    Column("project_id", Uuid, nullable=False),
    scoped_fk("project_id", "projects"),
    Column("name", Text, nullable=False),
    Column("target_key", Text, nullable=False),
    Column("config_version", Integer, nullable=False, server_default="1"),
    Column("health", Text, nullable=False, server_default="pending"),
    Column("fail_streak", Integer, nullable=False, server_default="0"),
    Column("success_streak", Integer, nullable=False, server_default="0"),
    timestamp("phase_at"),
    timestamp("next_due_at"),
    optional_time("last_evaluated_slot"),
    optional_time("streak_started_at"),
    Column("lease_token", Uuid),
    optional_time("lease_expires_at"),
    optional_time("claimed_slot"),
    optional_time("paused_at"),
    optional_time("archived_at"),
    created(),
    CheckConstraint("fail_streak >= 0 and success_streak >= 0", name="streaks"),
    CheckConstraint(
        "(lease_token is null) = (lease_expires_at is null) and "
        "(lease_token is null) = (claimed_slot is null)",
        name="lease",
    ),
    CheckConstraint(
        "health in ('pending','healthy','degraded','suspected','down','recovering')", name="health"
    ),
)
Index(
    "uq_monitor_active_name",
    monitors.c.project_id,
    monitors.c.name,
    unique=True,
    postgresql_where=monitors.c.archived_at.is_(None),
)
Index(
    "ix_monitor_due",
    monitors.c.next_due_at,
    monitors.c.id,
    postgresql_where=monitors.c.archived_at.is_(None) & monitors.c.paused_at.is_(None),
)
Index("ix_monitors_workspace_page", monitors.c.workspace_id, monitors.c.created_at, monitors.c.id)
configs = Table(
    "monitor_configs",
    metadata,
    tenant(),
    Column("monitor_id", Uuid, primary_key=True),
    Column("version", Integer, primary_key=True),
    scoped_fk("monitor_id", "monitors"),
    UniqueConstraint("workspace_id", "monitor_id", "version"),
    Column("method", Text, nullable=False, server_default="GET"),
    Column("interval_s", Integer, nullable=False, server_default="60"),
    Column("timeout_ms", Integer, nullable=False, server_default="5000"),
    Column("expected_codes", ARRAY(SmallInteger), nullable=False),
    Column("slow_ms", Integer),
    Column("fail_threshold", Integer, nullable=False, server_default="2"),
    Column("recover_threshold", Integer, nullable=False, server_default="2"),
    Column("assertion", JSONB(none_as_null=True)),
    Column("headers", JSONB, nullable=False, server_default=text("'{}'::jsonb")),
    timestamp("effective_at"),
    CheckConstraint(
        "interval_s in (60,120,300,900) and timeout_ms between 1000 and 10000",
        name="interval_timeout",
    ),
    CheckConstraint(
        "fail_threshold between 1 and 5 and recover_threshold between 1 and 5", name="thresholds"
    ),
    CheckConstraint(
        "cardinality(expected_codes) between 1 and 12 and "
        "200 <= ALL(expected_codes) and 599 >= ALL(expected_codes)",
        name="codes",
    ),
    CheckConstraint(
        "method in ('GET','HEAD') and (slow_ms is null or slow_ms > 0)", name="method_slow"
    ),
)
results = Table(
    "check_results",
    metadata,
    tenant(),
    Column("monitor_id", Uuid, primary_key=True),
    Column("scheduled_at", DateTime(timezone=True), primary_key=True),
    Column("config_version", Integer, nullable=False),
    ForeignKeyConstraint(
        ["workspace_id", "monitor_id", "config_version"],
        ["monitor_configs.workspace_id", "monitor_configs.monitor_id", "monitor_configs.version"],
    ),
    timestamp("started_at"),
    timestamp("finished_at"),
    Column("outcome", Text, nullable=False),
    Column("reason", Text, nullable=False),
    Column("status_code", SmallInteger),
    Column("latency_ms", Integer),
    Column("duration_ms", Integer, nullable=False),
    Column("attempt_count", Integer, nullable=False, server_default="1"),
    Column("omitted_slots", Integer, nullable=False, server_default="0"),
    Column("maintenance", Boolean, nullable=False, server_default=text("false")),
    CheckConstraint("outcome in ('pass','slow','fail','unknown')", name="outcome"),
    CheckConstraint(
        "duration_ms >= 0 and latency_ms >= 0 and attempt_count > 0", name="measurement"
    ),
)
Index("ix_results_retention", results.c.scheduled_at)
incidents = Table(
    "incidents",
    metadata,
    id_column(),
    tenant(),
    scoped_unique(),
    Column("monitor_id", Uuid, nullable=False),
    scoped_fk("monitor_id", "monitors"),
    Column("severity", Text, nullable=False, server_default="major"),
    timestamp("first_failure_at"),
    timestamp("opened_at"),
    optional_time("first_recovery_at"),
    optional_time("resolved_at"),
    Column("resolution_reason", Text),
    optional_time("acknowledged_at"),
    Column("acknowledged_by", Uuid, ForeignKey("users.id", ondelete="SET NULL")),
    CheckConstraint("severity in ('minor','major','critical')", name="severity"),
    CheckConstraint(
        "first_failure_at <= opened_at and (resolved_at is null or resolved_at >= opened_at)",
        name="chronology",
    ),
)
Index(
    "uq_incident_open",
    incidents.c.monitor_id,
    unique=True,
    postgresql_where=incidents.c.resolved_at.is_(None),
)
Index(
    "ix_incidents_workspace_page", incidents.c.workspace_id, incidents.c.opened_at, incidents.c.id
)
events = Table(
    "incident_events",
    metadata,
    id_column(),
    tenant(),
    scoped_unique(),
    Column("incident_id", Uuid, nullable=False),
    scoped_fk("incident_id", "incidents"),
    Column("kind", Text, nullable=False),
    timestamp("occurred_at"),
    Column("actor_id", Uuid, ForeignKey("users.id", ondelete="SET NULL")),
    Column("details", JSONB, nullable=False, server_default=text("'{}'::jsonb")),
)
Index("ix_events_incident_page", events.c.incident_id, events.c.occurred_at, events.c.id)
windows = Table(
    "maintenance_windows",
    metadata,
    id_column(),
    tenant(),
    Column("monitor_id", Uuid, nullable=False),
    scoped_fk("monitor_id", "monitors"),
    timestamp("starts_at"),
    timestamp("ends_at"),
    Column("reason", Text, nullable=False),
    optional_time("cancelled_at"),
    created(),
    CheckConstraint("ends_at > starts_at", name="period"),
)
Index("ix_windows_monitor_period", windows.c.monitor_id, windows.c.starts_at, windows.c.ends_at)
pages = Table(
    "status_pages",
    metadata,
    id_column(),
    tenant(),
    scoped_unique(),
    Column("slug", Text, nullable=False, unique=True),
    Column("title", Text, nullable=False),
    Column("description", Text, nullable=False, server_default=""),
    Column("accent", Text, nullable=False, server_default="cobalt"),
    optional_time("published_at"),
    optional_time("archived_at"),
    created(),
)
components = Table(
    "status_page_components",
    metadata,
    tenant(),
    Column("status_page_id", Uuid, primary_key=True),
    scoped_fk("status_page_id", "status_pages"),
    Column("monitor_id", Uuid, primary_key=True),
    scoped_fk("monitor_id", "monitors"),
    Column("display_name", Text, nullable=False),
    Column("position", Integer, nullable=False),
    UniqueConstraint("status_page_id", "position"),
)
channels = Table(
    "notification_channels",
    metadata,
    id_column(),
    tenant(),
    scoped_unique(),
    Column("kind", Text, nullable=False),
    Column("label", Text, nullable=False),
    Column("enabled", Boolean, nullable=False, server_default=text("true")),
    Column("on_open", Boolean, nullable=False, server_default=text("true")),
    Column("on_recover", Boolean, nullable=False, server_default=text("true")),
    optional_time("archived_at"),
    created(),
    CheckConstraint("kind in ('in_app','mailpit')", name="kind"),
)
Index(
    "uq_channel_active_kind",
    channels.c.workspace_id,
    channels.c.kind,
    unique=True,
    postgresql_where=channels.c.archived_at.is_(None),
)
deliveries = Table(
    "notification_deliveries",
    metadata,
    id_column(),
    tenant(),
    Column("event_id", Uuid, nullable=False),
    scoped_fk("event_id", "incident_events"),
    Column("channel_id", Uuid, nullable=False),
    scoped_fk("channel_id", "notification_channels"),
    Column("state", Text, nullable=False, server_default="queued"),
    Column("attempt_count", Integer, nullable=False, server_default="0"),
    timestamp("next_attempt_at"),
    Column("lease_token", Uuid),
    optional_time("lease_expires_at"),
    optional_time("sent_at"),
    optional_time("read_at"),
    created(),
    UniqueConstraint("event_id", "channel_id"),
    CheckConstraint("state in ('queued','sent','failed','suppressed')", name="state"),
)
Index(
    "ix_deliveries_due",
    deliveries.c.next_attempt_at,
    deliveries.c.id,
    postgresql_where=deliveries.c.state == "queued",
)
Index(
    "ix_deliveries_workspace_page",
    deliveries.c.workspace_id,
    deliveries.c.created_at,
    deliveries.c.id,
)
attempts = Table(
    "notification_delivery_attempts",
    metadata,
    Column(
        "delivery_id",
        Uuid,
        ForeignKey("notification_deliveries.id", ondelete="CASCADE"),
        primary_key=True,
    ),
    Column("attempt_no", Integer, primary_key=True),
    timestamp("attempted_at"),
    Column("result", Text, nullable=False),
    Column("error_code", Text),
)
audit = Table(
    "audit_logs",
    metadata,
    id_column(),
    tenant(),
    Column("actor_id", Uuid, ForeignKey("users.id", ondelete="SET NULL")),
    Column("action", Text, nullable=False),
    Column("entity_type", Text, nullable=False),
    Column("entity_id", Uuid, nullable=False),
    timestamp("occurred_at", default=func.now()),
    Column("details", JSONB, nullable=False, server_default=text("'{}'::jsonb")),
)
Index(
    "ix_audit_history",
    audit.c.workspace_id,
    audit.c.entity_type,
    audit.c.entity_id,
    audit.c.occurred_at,
)
idempotency = Table(
    "idempotency_keys",
    metadata,
    Column("workspace_id", Uuid, ForeignKey("workspaces.id"), primary_key=True),
    Column("user_id", Uuid, ForeignKey("users.id"), primary_key=True),
    Column("operation", Text, primary_key=True),
    Column("key", Text, primary_key=True),
    Column("request_hash", LargeBinary, nullable=False),
    Column("response", JSONB, nullable=False),
    timestamp("expires_at"),
)
heartbeats = Table(
    "worker_heartbeats",
    metadata,
    Column("id", Uuid, primary_key=True),
    timestamp("seen_at"),
    Column("canary_ok", Boolean, nullable=False),
)
