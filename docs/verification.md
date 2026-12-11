# Verification record

The baseline targets are p95 scheduling lag below five seconds and p95 dashboard HTTP latency below 300 ms in the healthy local 100-monitor benchmark. Review the fixture, load duration, concurrency, and observation counts with any timing.

## Automated checks

The PostgreSQL suite covers fresh schema creation, tenant boundaries, refresh-token reuse detection, two claimers, expired leases, stale result rejection, incident recovery, delivery intents, and public status projection. Domain tests cover occurrence thresholds, flapping, and maintenance-adjusted coverage. Browser tests cover replay on desktop and mobile and the local signed-in monitor-management workflow.

## Deployment gate

The hosted read-only candidate requires its own 24-hour soak and free-tier resource check. Static replay data is synthetic. It does not represent a production SLA or a measured load test.
