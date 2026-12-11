# ₹0 deployment

## GitHub Pages portfolio

The Pages workflow builds the frontend in replay mode. Set the public repository's Pages source to **GitHub Actions** and run **Publish portfolio replay**, or push to `main` after enabling it. The site contains controlled synthetic observations and opens without an account. Provide the repository URL through `VITE_REPOSITORY_URL` when building outside the workflow.

To produce the same static site locally, run from `frontend` in PowerShell.

```powershell
$env:VITE_APP_MODE = 'replay'
npm.cmd run build -- --outDir dist-replay
Remove-Item Env:VITE_APP_MODE
```

## Live read-only demo on an eligible free account

Use one provider subdomain and a PostgreSQL database on the Free plan. Provision the application as an ASGI user program, run the worker as a foreground supervised service with no port, and keep live frontend assets and worker configuration on the same release. Build the browser assets locally under Node 24 using `VITE_APP_MODE=public` and copy `frontend/dist` alongside the release. Use the provided HTTPS origin for both `PULSE_ORIGIN` and `PULSE_FIXTURE_ORIGIN`.

| Setting | Hosted demo value |
|---|---|
| `PULSE_MODE` | `demo` |
| `PULSE_DATABASE_URL` | Hosted PostgreSQL URL using `postgresql+psycopg` |
| `PULSE_ORIGIN`, `PULSE_FIXTURE_ORIGIN` | Exact HTTPS origin on the assigned subdomain |
| `PULSE_FRONTEND_DIR` | Absolute path to the public frontend build |
| `PULSE_SERVE_FIXTURE` | `true` |
| `PULSE_WORKER_SLOTS`, `PULSE_HOST_SLOTS`, `PULSE_POOL_SIZE` | `2`, `1`, `2` |
| `PULSE_MAILPIT_ENABLED` | `false` |
| `PULSE_RETENTION_DAYS` | `7` |

From the backend directory on the host, install the locked environment with `uv sync --locked --no-dev`, run `uv run alembic upgrade head`, and run `uv run python -m pulse.seed`. Set the ASGI site command to `.venv/bin/uvicorn pulse.app:app --host "$IP" --port "$PORT" --no-access-log` and the worker command to `.venv/bin/python -m pulse.worker`. Use the host's supported HTTPS configuration and validate that direct requests to write APIs yield 404 in demo mode. Review storage usage, trigger a worker restart, and check that probes continue with zero viewers and that freshness changes appropriately during downtime.

Release gate is 24 hours of two monitored fixtures, a successful restart recovery, and observed peak use below 70% of available resources. Use the static Pages walkthrough instead if account eligibility, service supervision, or resource limits block qualification. No payment, credit, paid DNS, AWS account, or paid mail service is required for the portfolio.

[Free plan limits](https://help.alwaysdata.com/en/docs/admin-billing/billing/public-cloud-prices/) · [Hosted ASGI](https://help.alwaysdata.com/en/docs/web-hosting/languages/python/configuration/) · [Supervised worker](https://help.alwaysdata.com/en/docs/web-hosting/services/)
