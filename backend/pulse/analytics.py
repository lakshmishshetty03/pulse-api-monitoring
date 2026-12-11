from bisect import bisect_right
from datetime import timedelta
from itertools import pairwise

from sqlalchemy import select

from .schema import audit, configs, incidents, results, windows


def union_intervals(intervals):
    merged = []
    for start, end in sorted(intervals):
        if end <= start:
            continue
        if merged and merged[-1][1] >= start:
            merged[-1] = (merged[-1][0], max(end, merged[-1][1]))
        else:
            merged.append((start, end))
    return merged


def overlap(start, stop, left, right):
    return max(0.0, (min(stop, right) - max(start, left)).total_seconds())


def percentile(values, rank):
    if not values:
        return None
    index = (len(values) - 1) * rank
    lower = int(index)
    upper = min(lower + 1, len(values) - 1)
    return round(values[lower] + (values[upper] - values[lower]) * (index - lower), 1)


def duration_metrics(up, down, excluded, total):
    observed = up + down
    eligible = max(0, total - excluded)
    return {
        "availability": round(100 * up / observed, 3) if observed else None,
        "coverage": round(100 * observed / eligible, 3) if eligible else None,
        "up_s": round(up, 3),
        "down_s": round(down, 3),
        "excluded_s": round(excluded, 3),
        "unknown_s": round(max(0, eligible - observed), 3),
    }


def summarize(start, end, observations, exclusions):
    excluded = sum(overlap(start, end, left, right) for left, right in exclusions)
    up = down = 0.0
    qualified = failed = unknown = timeouts = 0
    latencies = []
    exclusion_ends = [right for _, right in exclusions]
    for row, slot_end in observations:
        if row.maintenance:
            continue
        left, right = max(start, row.scheduled_at), min(end, slot_end)
        if left >= right:
            continue
        index = bisect_right(exclusion_ends, left)
        covered = (right - left).total_seconds()
        while index < len(exclusions) and exclusions[index][0] < right:
            covered -= overlap(left, right, *exclusions[index])
            index += 1
        if covered <= 0:
            continue
        if row.outcome == "fail":
            down += covered
        elif row.outcome in {"pass", "slow"}:
            up += covered
        if start <= row.scheduled_at < end:
            if row.outcome == "unknown":
                unknown += 1
                continue
            qualified += 1
            failed += row.outcome == "fail"
            timeouts += row.reason == "timeout"
            if row.latency_ms is not None:
                latencies.append(row.latency_ms)
    latencies.sort()
    return {
        **duration_metrics(up, down, excluded, (end - start).total_seconds()),
        "check_count": qualified,
        "unknown_checks": unknown,
        "failed_checks": failed,
        "timeouts": timeouts,
        "error_rate": round(100 * failed / qualified, 3) if qualified else None,
        "latency_count": len(latencies),
        "average_ms": round(sum(latencies) / len(latencies), 1) if latencies else None,
        "p50_ms": percentile(latencies, 0.5),
        "p95_ms": percentile(latencies, 0.95),
        "p99_ms": percentile(latencies, 0.99),
    }


def incident_metrics(episodes, evidence, exclusions, start, end):
    restorations = [
        (episode.first_recovery_at - episode.first_failure_at).total_seconds()
        for episode in episodes
        if episode.resolution_reason == "recovered"
        and episode.first_recovery_at is not None
        and episode.resolved_at is not None
        and start <= episode.resolved_at < end
    ]
    slots = [row.scheduled_at for row, _ in evidence]
    exclusion_starts = [left for left, _ in exclusions]
    exclusion_ends = [right for _, right in exclusions]
    operating_times = []
    for previous, following in pairwise(episodes):
        left, right = previous.first_recovery_at, following.first_failure_at
        if (
            previous.resolution_reason != "recovered"
            or left is None
            or not start <= left < right <= end
        ):
            continue
        observations = evidence[
            bisect_right(slots, left - timedelta(minutes=15)) : bisect_right(slots, right)
        ]
        cycle_exclusions = exclusions[
            bisect_right(exclusion_ends, left) : bisect_right(exclusion_starts, right)
        ]
        sample = summarize(left, right, observations, cycle_exclusions)
        if sample["up_s"] + sample["down_s"]:
            operating_times.append(sample["up_s"])
    return {
        "mttr_s": round(sum(restorations) / len(restorations), 3) if restorations else None,
        "mttr_sample_count": len(restorations),
        "mtbf_s": round(sum(operating_times) / len(operating_times), 3)
        if operating_times
        else None,
        "mtbf_sample_count": len(operating_times),
        "open_incident_count": sum(
            episode.resolved_at is None or episode.resolved_at >= end for episode in episodes
        ),
    }


def availability_objective(summary, target):
    if target is None:
        return None
    known = summary["up_s"] + summary["down_s"]
    eligible = known + summary["unknown_s"]
    if not known or not eligible or 100 * known / eligible < 95:
        return {"target_pct": target, "state": "insufficient_coverage"}
    return {
        "target_pct": target,
        "state": "met" if 100 * summary["up_s"] / known >= target else "missed",
    }


async def report(session, monitor, start, end, minutes, target=None):
    mid = monitor.id
    base = select(results, configs.c.interval_s).join(
        configs,
        (configs.c.monitor_id == results.c.monitor_id)
        & (configs.c.version == results.c.config_version),
    )
    rows = (
        (
            await session.execute(
                base.where(
                    results.c.monitor_id == mid,
                    results.c.scheduled_at >= start - timedelta(minutes=15),
                    results.c.scheduled_at < end,
                ).order_by(results.c.scheduled_at)
            )
        )
        .mappings()
        .all()
    )
    versions = (
        await session.execute(
            select(configs.c.version, configs.c.effective_at)
            .where(configs.c.monitor_id == mid)
            .order_by(configs.c.version)
        )
    ).all()
    next_versions = {
        previous.version: following.effective_at for previous, following in pairwise(versions)
    }
    maintenance = (
        (
            await session.execute(
                select(windows).where(
                    windows.c.monitor_id == mid,
                    windows.c.starts_at < end,
                    windows.c.ends_at > start,
                )
            )
        )
        .mappings()
        .all()
    )
    exclusions = [(row.starts_at, min(row.ends_at, row.cancelled_at or end)) for row in maintenance]
    mode_events = (
        await session.execute(
            select(audit.c.action, audit.c.occurred_at)
            .where(
                audit.c.workspace_id == monitor.workspace_id,
                audit.c.entity_type == "monitor",
                audit.c.entity_id == mid,
                audit.c.action.in_(["paused", "resumed"]),
                audit.c.occurred_at < end,
            )
            .order_by(audit.c.occurred_at, audit.c.id)
        )
    ).all()
    paused = None
    boundaries = []
    for event in mode_events:
        boundaries.append(event.occurred_at)
        if event.action == "paused":
            paused = event.occurred_at
        elif paused is not None:
            exclusions.append((paused, event.occurred_at))
            paused = None
    if paused is not None:
        exclusions.append((paused, end))
    if monitor.created_at > start:
        exclusions.append((start, min(end, monitor.created_at)))
    if monitor.archived_at and monitor.archived_at < end:
        exclusions.append((max(start, monitor.archived_at), end))
    intervals = union_intervals(exclusions)
    observations = []
    for index, row in enumerate(rows):
        slot_end = min(
            row.scheduled_at + timedelta(seconds=row.interval_s),
            next_versions.get(row.config_version, end),
        )
        boundary = bisect_right(boundaries, row.scheduled_at)
        if boundary < len(boundaries):
            slot_end = min(slot_end, boundaries[boundary])
        if index + 1 < len(rows):
            slot_end = min(slot_end, rows[index + 1].scheduled_at)
        observations.append((row, slot_end))
    slots = [row.scheduled_at for row in rows]
    episodes = (
        (
            await session.execute(
                select(incidents)
                .where(
                    incidents.c.monitor_id == mid,
                    incidents.c.opened_at < end,
                    incidents.c.resolved_at.is_(None) | (incidents.c.resolved_at >= start),
                )
                .order_by(incidents.c.first_failure_at, incidents.c.id)
            )
        )
        .mappings()
        .all()
    )
    output = []
    left = start
    while left < end:
        right = min(left + timedelta(minutes=minutes), end)
        imin = bisect_right(slots, left - timedelta(minutes=15))
        imax = bisect_right(slots, right)
        output.append(
            {
                "start": left,
                "end": right,
                **summarize(left, right, observations[imin:imax], intervals),
            }
        )
        left = right
    summary = summarize(start, end, observations, intervals)
    return {
        "start": start,
        "end": end,
        "bucket_minutes": minutes,
        "buckets": output,
        "summary": summary,
        "incidents": incident_metrics(episodes, observations, intervals, start, end),
        "availability_objective": availability_objective(summary, target),
    }
