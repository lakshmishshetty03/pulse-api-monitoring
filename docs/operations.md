# Operations and verification

From the repository root, `./scripts/verify.ps1` runs the backend checks against a dedicated local test database. Add `-Browser` to test the public replay. The steps below show the same dependency and test commands explicitly.

## Test the API, migrations, and UI

The example below creates a dedicated local database. If it already exists, reuse it for local testing or use a fresh name in the same commands.

```powershell
docker compose up -d --wait postgres
docker compose exec -T postgres createdb -U pulse pulse_test
$env:PULSE_DATABASE_URL = 'postgresql+psycopg://pulse:pulse_local@127.0.0.1:54329/pulse_test'
$env:PULSE_TEST_DATABASE_URL = $env:PULSE_DATABASE_URL
Push-Location backend
try {
  uv sync --locked
  uv run alembic upgrade head
  uv run alembic check
  uv run ruff check
  uv run ruff format --check
  uv run pytest -q
} finally {
  Pop-Location
}
```

In a frontend terminal run `npm.cmd ci`, `npx.cmd playwright install chromium`, and `npm.cmd run test:e2e`. With the Compose stack up, set `$env:PULSE_E2E_LIVE = '1'` in the frontend terminal and rerun to test registration, fixture monitor creation, and pause/resume. Tests create disposable local workspaces with fixture-shaped data.

## Backup and restore drill

Use a new destination database for each drill. Keep dumps in the ignored `backups` directory or another access-restricted location.
Run `./scripts/backup.ps1` to create a local backup of the application's PostgreSQL database.

```powershell
$backup = "pulse-$(Get-Date -Format 'yyyyMMdd-HHmmss').dump"
$restoreDb = 'pulse_restore_' + (Get-Date -Format 'yyyyMMddHHmmss')
New-Item -ItemType Directory -Force backups | Out-Null
docker compose exec -T postgres pg_dump -U pulse -Fc -d pulse -f "/tmp/$backup"
docker compose cp "postgres:/tmp/$backup" "backups/$backup"
docker compose exec -T postgres createdb -U pulse $restoreDb
docker compose exec -T postgres pg_restore -U pulse --no-owner --no-privileges --exit-on-error -d $restoreDb "/tmp/$backup"
docker compose exec -T postgres psql -U pulse -d $restoreDb -c "SELECT count(*) FROM check_results"
```

Compare source and restore row counts while the worker is stopped or record any writes after the backup timestamp. Run a health-check smoke test against the restored database. The recovery targets are a daily dump and restoration within two hours. A running worker's liveness signal is distinct from database readiness. Restarting API or worker processes leaves PostgreSQL's persisted workload intact.

## Benchmark an authorized local fixture

Use a *fresh* benchmark database per run to avoid probes from previous trials skewing results. The benchmark only accepts a database named `pulse_benchmark` or a name with that prefix. The harness serves an HTTP API and an HTTP fixture on temporary loopback ports and runs the normal claim/finalization loop. It writes results to PostgreSQL for inspection. It does not send email.

```powershell
docker compose exec -T postgres createdb -U pulse pulse_benchmark
$env:PULSE_DATABASE_URL = 'postgresql+psycopg://pulse:pulse_local@127.0.0.1:54329/pulse_benchmark'
Push-Location backend
try {
  uv run alembic upgrade head
  uv run python -m pulse.benchmark --monitors 100 --readers 10 --seconds 1800 --profile healthy
} finally {
  Pop-Location
}
```

Repeat with 10 monitors and with `mixed` and `slow` profiles. Slow responses take two seconds. Keep track of the revision, machine, scheduler lag, request latency, pool errors, check counts, and CPU/disk use. A 1,000-monitor run is exploratory. An all-timeout workload and a worker-kill exercise are separate capacity and recovery cases. Initial goals for the healthy 100-monitor case are p95 start lag below 5 seconds and p95 dashboard reads below 300 ms with 10 concurrent reader tasks.

For an isolated comparison, manually run **Benchmark controlled monitoring** in the public repository's Actions tab. It benchmarks the same local fixture against a fresh PostgreSQL service on a standard GitHub runner and retains the JSON report for seven days.
