from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from pulse.analytics import availability_objective, incident_metrics, summarize, union_intervals
from pulse.monitoring import advance, latest_slot

NOW = datetime(2026, 12, 11, tzinfo=UTC)


@pytest.mark.parametrize(
    ("outcomes", "events", "final"),
    [
        (["pass", "fail", "pass"], [], "healthy"),
        (["fail", "unknown", "fail"], [], "suspected"),
        (
            ["fail", "fail", "pass", "fail", "pass", "slow"],
            ["opened", "recovery_started", "recovery_interrupted", "recovery_started", "recovered"],
            "degraded",
        ),
        (
            ["fail", "fail", "pass", "unknown", "pass", "pass"],
            ["opened", "recovery_started", "recovery_started", "recovered"],
            "healthy",
        ),
    ],
)
def test_incident_evidence(outcomes, events, final):
    monitor = SimpleNamespace(
        health="pending", fail_streak=0, success_streak=0, streak_started_at=None
    )
    observed_events = []
    opened = False
    for i, outcome in enumerate(outcomes):
        monitor = advance(
            monitor,
            outcome=outcome,
            slot=NOW + timedelta(minutes=i),
            fail_threshold=2,
            recover_threshold=2,
            opened=opened,
            reset=False,
        )
        if monitor.event:
            observed_events.append(monitor.event)
        if monitor.event == "opened":
            opened = True
        elif monitor.event == "recovered":
            opened = False
    assert observed_events == events
    assert monitor.health == final


def test_latest_due_slot_does_not_replay_old_checks():
    assert latest_slot(NOW, NOW + timedelta(seconds=195), 60) == NOW + timedelta(minutes=3)


def test_coverage_excludes_overlapping_maintenance_and_counts_unknown():
    row = SimpleNamespace(
        scheduled_at=NOW,
        outcome="pass",
        maintenance=False,
        latency_ms=120,
        reason="expected_response",
    )
    exclusions = union_intervals(
        [
            (NOW + timedelta(seconds=30), NOW + timedelta(seconds=45)),
            (NOW + timedelta(seconds=40), NOW + timedelta(seconds=60)),
        ]
    )
    summary = summarize(
        NOW, NOW + timedelta(minutes=2), [(row, NOW + timedelta(minutes=1))], exclusions
    )
    assert summary["up_s"] == 30
    assert summary["excluded_s"] == 30
    assert summary["unknown_s"] == 60
    assert summary["coverage"] == 33.333
    assert summary["availability"] == 100
    assert availability_objective(summary, 99.9)["state"] == "insufficient_coverage"


def test_incident_metrics_use_completed_cycles():
    minute = timedelta(minutes=1)
    first = SimpleNamespace(
        first_failure_at=NOW,
        first_recovery_at=NOW + minute,
        resolved_at=NOW + 2 * minute,
        resolution_reason="recovered",
    )
    second = SimpleNamespace(
        first_failure_at=NOW + 3 * minute,
        first_recovery_at=None,
        resolved_at=None,
        resolution_reason=None,
    )
    evidence = [
        (
            SimpleNamespace(
                scheduled_at=NOW + value * minute,
                outcome="pass",
                maintenance=False,
                latency_ms=100,
                reason="expected_response",
            ),
            NOW + (value + 1) * minute,
        )
        for value in (1, 2)
    ]
    metrics = incident_metrics([first, second], evidence, [], NOW, NOW + 5 * minute)
    assert metrics == {
        "mttr_s": 60.0,
        "mttr_sample_count": 1,
        "mtbf_s": 120.0,
        "mtbf_sample_count": 1,
        "open_incident_count": 1,
    }
