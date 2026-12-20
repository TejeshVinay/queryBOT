#requires -Version 5.1
<#
.SYNOPSIS
    Local CI gate for QueryBOT (Windows).

.DESCRIPTION
    Runs the backend test suite (embedded PostgreSQL 16.2 unless QB_TEST_DATABASE_URL is
    set), the independent fixture verification and the frontend build + Vitest suite.
    Exits non-zero on the first failing step so the gate cannot report a false pass.

.EXAMPLE
    ./scripts/ci.ps1
#>
$ErrorActionPreference = "Stop"
Set-StrictMode -Version Latest

$root = Split-Path -Parent $PSScriptRoot
$env:VIRTUAL_ENV = ""

function Invoke-Checked {
    param(
        [Parameter(Mandatory = $true)][string]$Name,
        [Parameter(Mandatory = $true)][string]$Directory,
        [Parameter(Mandatory = $true)][scriptblock]$Action
    )

    Write-Host ""
    Write-Host "=== $Name ==="
    Push-Location $Directory
    try {
        & $Action
        $code = $LASTEXITCODE
        if ($code -ne 0) {
            throw "$Name failed (exit $code)"
        }
    }
    finally {
        Pop-Location
    }
}

Push-Location $root
try {
    if ($env:QB_AUDIT_DEPENDENCIES -eq "1") {
        Invoke-Checked "backend: dependency audit" (Join-Path $root "backend") { uv audit --locked }
        Invoke-Checked "frontend: dependency audit" (Join-Path $root "frontend") { npm audit }
    }
    Invoke-Checked "backend: uv sync --locked + pytest" (Join-Path $root "backend") {
        uv sync --locked
        if ($LASTEXITCODE -ne 0) { return }
        uv run pytest -q
    }

    Invoke-Checked "fixtures: independent verifier" (Join-Path $root "fixtures/alerts") {
        uv sync --locked
        if ($LASTEXITCODE -ne 0) { return }
        uv run python verify.py
    }

    Invoke-Checked "oracle probe: pytest" (Join-Path $root "tools/oracle_probe") {
        uv sync --locked
        if ($LASTEXITCODE -ne 0) { return }
        uv run pytest -q
    }

    Invoke-Checked "frontend: npm ci + build + vitest" (Join-Path $root "frontend") {
        npm ci --no-audit --no-fund
        if ($LASTEXITCODE -ne 0) { return }
        npm run build
        if ($LASTEXITCODE -ne 0) { return }
        npx vitest run
    }
}
finally {
    Pop-Location
}

Write-Host ""
Write-Host "CI passed"
