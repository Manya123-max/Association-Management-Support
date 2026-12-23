<#
.SYNOPSIS
  Copies this machine's local console database into a shared Postgres.

.DESCRIPTION
  Run this ONCE, from the machine whose data you want to keep, before anyone
  points their console at the shared database. It overwrites matching tables in
  the target, so running it later would discard work other people have done.

  The dump and restore both happen inside the cms-db container, so the SQL never
  crosses the Windows shell and cannot be mangled by text encoding.

.PARAMETER Target
  The shared database URL in plain libpq form, for example:
    postgresql://user:password@ep-xyz.eu-central-1.aws.neon.tech/console?sslmode=require
  A SQLAlchemy-style prefix (+asyncpg, +psycopg2) is accepted and stripped.

.EXAMPLE
  .\scripts\copy-db-to-shared.ps1 -Target "postgresql://...?sslmode=require"
#>
param(
    [Parameter(Mandatory = $true)][string]$Target,
    [switch]$Force
)

$ErrorActionPreference = 'Stop'
Set-Location (Split-Path $PSScriptRoot -Parent)

# Accept the SQLAlchemy forms used in .env and reduce them to what psql understands.
$clean = $Target -replace '\+asyncpg', '' -replace '\+psycopg2', ''
if ($clean -notmatch '^postgres(ql)?://') {
    throw "Target must start with postgresql:// - got '$($clean.Substring(0, [Math]::Min(24, $clean.Length)))...'"
}

$dbUser = if ($env:POSTGRES_USER) { $env:POSTGRES_USER } else { 'cms_user' }
$dbName = if ($env:POSTGRES_DB)   { $env:POSTGRES_DB }   else { 'cms_db' }

# Show the destination without printing the password back to the screen.
$redacted = $clean -replace '://[^@]*@', '://***@'
Write-Host ""
Write-Host "  Source      : local cms-db container ($dbName)" -ForegroundColor Gray
Write-Host "  Destination : $redacted" -ForegroundColor Gray
Write-Host ""
Write-Host "  This OVERWRITES matching tables in the destination." -ForegroundColor Yellow
Write-Host ""

if (-not $Force) {
    $answer = Read-Host "  Type the word 'copy' to proceed"
    if ($answer -ne 'copy') { Write-Host "  Cancelled - nothing was changed." -ForegroundColor Gray; exit 1 }
}

Write-Host "  Counting rows at the source..." -ForegroundColor Gray
$before = docker compose exec -T cms-db psql -U $dbUser -d $dbName -tAc "select count(*) from users"
Write-Host "    users here: $($before.Trim())"

Write-Host "  Copying (this can take a minute)..." -ForegroundColor Gray
# Single exec: pg_dump pipes straight into psql inside the container.
$inner = "pg_dump -U $dbUser -d $dbName --no-owner --no-privileges --clean --if-exists | psql --quiet -v ON_ERROR_STOP=1 '$clean'"
docker compose exec -T cms-db sh -c $inner
if ($LASTEXITCODE -ne 0) { throw "Copy failed with exit code $LASTEXITCODE - the destination may be half-written." }

Write-Host "  Verifying at the destination..." -ForegroundColor Gray
$after = docker compose exec -T cms-db psql --quiet -tAc "select count(*) from users" $clean
Write-Host "    users there: $($after.Trim())"

if ($before.Trim() -eq $after.Trim()) {
    Write-Host ""
    Write-Host "  Done. Row counts match." -ForegroundColor Green
    Write-Host "  Now set DATABASE_URL in .env on every machine, then:" -ForegroundColor Gray
    Write-Host "    docker compose up -d --no-deps cms-backend" -ForegroundColor Gray
} else {
    Write-Host ""
    Write-Host "  Counts differ - check the destination before relying on it." -ForegroundColor Red
    exit 1
}
