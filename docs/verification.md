# Verification record

The baseline targets are p95 scheduling lag below five seconds and p95 dashboard HTTP latency below 300 ms in the healthy local 100-monitor benchmark. Review the fixture, load duration, concurrency, and observation counts with any timing.

## Automated checks

The PostgreSQL suite covers fresh schema creation, tenant boundaries, refresh-token reuse detection, two claimers, expired leases, stale result rejection, incident recovery, delivery intents, and public status projection. Domain tests cover occurrence thresholds, flapping, and maintenance-adjusted coverage. Browser tests cover replay on desktop and mobile and the local signed-in monitor-management workflow.

The local Compose smoke test produced one outage from a scheduled fixture check and delivered its opening alert to Mailpit on port 18025. The PostgreSQL restore drill restored four check results, one incident, and two delivery records into a fresh database. Counts matched the source snapshot.

## Local performance measurements

Runs used a Windows 11 machine with eight logical CPUs, Docker Desktop PostgreSQL, one worker, a loopback HTTP fixture, and ten asynchronous dashboard reader tasks. Other build and browser verification work ran on the machine. Dashboard p95 covers successful responses, with errors counted separately.

| Workload | Elapsed | Checks | Unknown / coalesced | Dashboard reads / errors | p95 check-start lag | p95 dashboard HTTP |
|---|---:|---:|---:|---:|---:|---:|
| 10 healthy monitors at 60 s, during local startup and browser verification | 66.08 s | 10 | 0 / 0 | 266 / 19 | 8.92 s | 3.60 s |
| 100 healthy monitors at 60 s, after batching claims and adjusting the local pool | 121.8 s | 204 | 0 / 0 | 671 / 0 | 8.34 s | 1.71 s |

Both local runs missed the timing targets. The 100-monitor follow-up had no dashboard errors, used 160 KiB for its result table and indexes, and consumed 56.58 process CPU seconds. The 10-monitor result is a separate run under different host contention. These measurements support no production or free-host capacity claim.

## Deployment gate

The hosted read-only candidate requires its own 24-hour soak and free-tier resource check. Static replay data is synthetic. It does not represent a production SLA or a measured load test.
