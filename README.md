# Pulse

Pulse monitors approved HTTP endpoints and turns scheduled observations into outage and recovery timelines. A durable PostgreSQL schedule coordinates independent async workers. Availability reports show how much evidence Pulse had for the selected window.

[Try the public portfolio replay](https://lakshmishshetty03.github.io/pulse-api-monitoring/) · [Continuous integration](https://github.com/lakshmishshetty03/pulse-api-monitoring/actions/workflows/ci.yml)

![Pulse dashboard in synthetic replay mode](docs/images/dashboard.png)

## Run locally

Use Docker Desktop in Linux-container mode and run these commands in PowerShell from the repository root.

```powershell
docker compose up -d --build --wait
docker compose exec api python -m pulse.seed
```

- [Pulse dashboard](http://localhost:8080) opens a synthetic replay immediately. Once the worker has produced fixture observations, the public demo can show live data.
- [Local workspace registration](http://localhost:8080/#/register) creates your own workspace. Create a project and then a monitor. Use `cycle` to observe recurring outages or `healthy` to start with a steady signal.
- [API reference](http://localhost:8080/docs) describes the local API.
- [Mailpit](http://localhost:18025) captures email on this machine. Add a Mailpit channel from Notifications before a new incident opens.
- Use `docker compose stop` to stop the stack. PostgreSQL data persists across normal restarts.

The Compose stack uses a loopback bind for local services and a local-only database password. To keep local browser sessions valid across API restarts, copy `.env.example` to `.env` and replace `PULSE_SECRET` with a random secret. Keep it out of version control.
Set `PULSE_WEB_PORT` or `PULSE_MAILPIT_WEB_PORT` in `.env` if you need different local ports.

## Two-minute walkthrough

Open **Incidents → Timeline** in the demo. The Gateway API timeline shows the second failure opening the incident and the second successful observation closing it. Open the monitor's check evidence to see its HTTP status and latency, then visit the public status page. In replay mode these are visibly labeled synthetic observations. In a live local presentation, seed the fixture demo in advance so the worker has time to record a full cycle.

[Read the timed demo script](docs/demo-script.md).

## Develop with uv

Run `docker compose up -d --wait postgres` from the root. In separate PowerShell terminals, change to `backend` and use the commands below. Use `.env.example` as a reference for settings. The Vite dev server uses `http://localhost:5173` as its browser origin.

| Process | Command |
|---|---|
| Dependencies and schema | `uv sync --locked`, then `uv run alembic upgrade head` |
| API | `uv run python -m pulse.app` |
| Fixture | `uv run uvicorn pulse.fixture:app --port 8001` |
| Worker | `uv run python -m pulse.worker` |
| Seed public demo | `uv run python -m pulse.seed` |
| React | From `frontend`, run `npm.cmd ci`, then `npm.cmd run dev` |

Psycopg uses a selector event loop on Windows. The native API and worker entry points choose it for you. Containers use the Linux defaults.

For backend-only browser testing, run `$env:PULSE_ORIGIN = 'http://127.0.0.1:8000'` before launching the API and open `http://127.0.0.1:8000/docs`. Sign in there and paste the browser's `pulse_csrf` cookie value into the documented header field for authenticated writes.

## Verify and operate

- [Architecture and design decisions](docs/architecture.md)
- [Testing, benchmark, and recovery runbook](docs/operations.md)
- [Free deployment and public replay](docs/deployment.md)
- [Benchmark and verification record](docs/verification.md)

Pulse can be developed and demonstrated with free tools. Public demo mode disables workspace mutation and SMTP and uses a fixed, operator-provided HTTPS origin. External target enrollment is a future feature gated on ownership verification and an isolated egress design.
