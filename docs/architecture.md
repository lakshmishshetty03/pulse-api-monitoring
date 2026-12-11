# Architecture

```mermaid
flowchart LR
    Browser --> API["FastAPI and React"]
    API --> PG[("PostgreSQL")]
    Worker["Independent worker"] <--> PG
    Worker --> Fixture["Controlled HTTP fixture"]
    Worker --> Mailpit["Local SMTP capture"]
    Pages["Static portfolio replay"] --> Visitor["Portfolio visitor"]
```

## Scheduling and incident invariants

A monitor's durable due time orders scheduling claims. A worker selects only work it has capacity to start, skips locked rows, commits a token, and uses HTTPX outside the transaction. The database clock coordinates leases and the monotonic clock measures HTTP timing. Finalization locks the monitor and checks the token, expiry, and configuration version. It persists one result per monitor and slot and advances to the next future slot. Missing slots remain unknown. A replacement worker can repeat a safe HTTP read after a crash.

A partial unique index allows one unresolved incident per monitor. The successful finalization commits the check, edits the incident, and records events and notification intents together. An interruption or maintenance window breaks confirmation streaks. Archive closes an open incident with archival status. Pause invalidates existing leases. A configuration edit starts a fresh schedule and preserves previous versions for analysis.

The worker currently probes a single configured fixture origin. Its effective capacity is the smaller of the global and per-host slot settings. The canary checks the same origin. Unknown transport conditions and slow target responses use distinct reason codes. The incident overview exposes sampled evidence and a time range, which makes the assumptions visible in an interview.

## API and persistence

The API is versioned under `/api/v1`. Membership is checked at each tenant route, and PostgreSQL composite foreign keys enforce same-workspace links. Access is stored in HttpOnly cookies. Browser mutations enforce origin and CSRF checks. Refresh families serialize rotation and reuse revocation. The account password is hashed with Argon2id. The public status projection returns approved component labels, health, timing, and allowed incident fields.

The database has immutable config versions, a partial due index, tenant-ordered history, and an append-only audit stream during retention. API, worker, and notification operations use short transactions. Migrations are revisioned and checked against the application schema. Rollups, TimescaleDB, and broker evaluation follow measured growth.

Analytics weights observed durations, clips at schedule changes and maintenance boundaries, and reports downtime, availability, coverage, error rate, and latency percentiles. The public overview uses a bounded check window for the example metrics. The private monitor uses the time-weighted analytics endpoint.

The monitor analytics endpoint also reports sampled MTTR for incidents resolved in the requested window and sampled MTBF for complete operating cycles with known evidence. Pass an optional `availability_target` as a percentage to assess an objective. Pulse requires at least 95% coverage to classify the objective as met or missed.

## Operating limits

The hosted demo uses one approved origin and read-only API routes. Native setup supports one worker or competing worker processes against the same PostgreSQL database. The portfolio build uses static replay data as a separate mode. The live deployment needs a two-monitor soak before it becomes part of a resume claim. Advanced reporting, arbitrary endpoint registration, private agents, and enterprise escalation are future work.
