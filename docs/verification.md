# Verification record

The baseline targets are p95 scheduling lag below five seconds and p95 dashboard HTTP latency below 300 ms in the healthy local 100-monitor benchmark. Review the fixture, load duration, concurrency, and observation counts with any timing.

## Automated checks

The PostgreSQL suite covers fresh schema creation, tenant boundaries, refresh-token reuse detection, two claimers, expired leases, stale result rejection, incident recovery, delivery intents, and public status projection. Domain tests cover occurrence thresholds, flapping, and maintenance-adjusted coverage. Browser tests cover replay on desktop and mobile and the local signed-in monitor-management workflow.

The local Compose smoke test produced one outage from a scheduled fixture check and delivered its opening alert to Mailpit on port 18025. The signed-in browser test registered a local operator and created, paused, and resumed a monitor. A worker stop and restart preserved three observations in the demo and advanced the count to five. The PostgreSQL restore drill restored four check results, one incident, and two delivery records into a fresh database. Counts matched the source snapshot.

## Local performance measurements

The Windows runs used eight logical CPUs and Docker Desktop PostgreSQL while other build and browser verification work was running. The isolated Linux run used a standard GitHub Actions runner with four logical CPUs and a fresh PostgreSQL service. Each benchmark used one worker, a loopback fixture, and ten asynchronous dashboard reader tasks. Dashboard p95 covers successful responses, with errors counted separately.

| Workload | Elapsed | Checks | Unknown / coalesced | Dashboard reads / errors | p95 check-start lag | p95 dashboard HTTP |
|---|---:|---:|---:|---:|---:|---:|
| 100 healthy monitors at 60 s, 30-minute Windows baseline with the original pool and claim path | 1801.33 s | 3,002 | 0 / 0 | 9,077 / 138 | 25.52 s | 2.11 s |
| 10 healthy monitors at 60 s, during local startup and browser verification | 66.08 s | 10 | 0 / 0 | 266 / 19 | 8.92 s | 3.60 s |
| 100 healthy monitors at 60 s, after batching claims and adjusting the local pool | 121.8 s | 204 | 0 / 0 | 671 / 0 | 8.34 s | 1.71 s |
| 100 healthy monitors at 60 s, isolated Linux comparison | 120.86 s | 200 | 0 / 0 | 1,166 / 0 | 1.87 s | 66.4 ms |

The isolated Linux run met both timing targets and had zero dashboard errors. Its result table and indexes consumed 136 KiB and the application benchmark process used 15.05 CPU seconds. The original 30-minute Windows baseline had database-pool timeout errors and used 744 KiB for results and indexes. The short Windows follow-up had no dashboard errors and still missed both latency targets. Run durations, host contention, and implementation revisions differ, so these rows do not establish a monitor-count scaling curve. Memory was not sampled during these measurements. [Isolated run and downloadable JSON](https://github.com/lakshmishshetty03/pulse-api-monitoring/actions/runs/48746175138)

## Deployment gate

The hosted read-only candidate requires its own 24-hour soak and free-tier resource check. Static replay data is synthetic. It does not represent a production SLA or a measured load test.
