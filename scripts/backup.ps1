[CmdletBinding()]
param()

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$name = "pulse-$(Get-Date -Format 'yyyyMMdd-HHmmss')-$([guid]::NewGuid().ToString('N').Substring(0, 6)).dump"
$folder = Join-Path $root 'backups'
$destination = Join-Path $folder $name

Push-Location $root
try {
    New-Item -ItemType Directory -Path $folder -Force | Out-Null
    docker compose exec -T postgres pg_dump -U pulse -Fc -d pulse -f "/tmp/$name"
    if ($LASTEXITCODE -ne 0) { throw 'PostgreSQL backup failed.' }
    docker compose cp "postgres:/tmp/$name" $destination
    if ($LASTEXITCODE -ne 0) { throw 'Backup copy failed.' }
    Get-Item -LiteralPath $destination
} finally {
    Pop-Location
}
