[CmdletBinding()]
param([switch]$Browser)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot

function Invoke-Checked {
    param([string]$Command, [string[]]$Arguments)
    & $Command @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "$Command failed with exit code $LASTEXITCODE."
    }
}

Push-Location $root
try {
    Invoke-Checked docker @('compose', 'up', '-d', '--wait', 'postgres')
    $exists = docker compose exec -T postgres psql -U pulse -d postgres -Aqt -c "SELECT 1 FROM pg_database WHERE datname = 'pulse_test'"
    if ($LASTEXITCODE -ne 0) { throw 'Could not inspect the local test database.' }
    if (($exists -join '').Trim() -ne '1') {
        Invoke-Checked docker @('compose', 'exec', '-T', 'postgres', 'createdb', '-U', 'pulse', 'pulse_test')
    }
    $savedDatabase = $env:PULSE_DATABASE_URL
    $savedTestDatabase = $env:PULSE_TEST_DATABASE_URL
    $env:PULSE_DATABASE_URL = 'postgresql+psycopg://pulse:pulse_local@127.0.0.1:54329/pulse_test'
    $env:PULSE_TEST_DATABASE_URL = $env:PULSE_DATABASE_URL
    Push-Location backend
    try {
        Invoke-Checked uv @('sync', '--locked')
        Invoke-Checked uv @('run', 'alembic', 'upgrade', 'head')
        Invoke-Checked uv @('run', 'alembic', 'check')
        Invoke-Checked uv @('run', 'ruff', 'check')
        Invoke-Checked uv @('run', 'ruff', 'format', '--check')
        Invoke-Checked uv @('run', 'pytest', '-q')
    } finally {
        $env:PULSE_DATABASE_URL = $savedDatabase
        $env:PULSE_TEST_DATABASE_URL = $savedTestDatabase
        Pop-Location
    }
    if ($Browser) {
        Push-Location frontend
        try {
            Invoke-Checked npm.cmd @('ci', '--no-audit', '--no-fund')
            Invoke-Checked npx.cmd @('playwright', 'install', 'chromium')
            Invoke-Checked npm.cmd @('run', 'test:e2e')
        } finally {
            Pop-Location
        }
    }
} finally {
    Pop-Location
}
