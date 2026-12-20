#!/usr/bin/env bash
# Local CI gate for QueryBOT (POSIX shells, including Git Bash on Windows).
# Runs the backend suite, the independent fixture verifier and the frontend build/tests.
set -euo pipefail

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
export VIRTUAL_ENV=""

step() {
    printf '\n=== %s ===\n' "$1"
}

if [[ "${QB_AUDIT_DEPENDENCIES:-0}" == "1" ]]; then
    step "backend: dependency audit"
    (cd "$root/backend" && uv audit --locked)
    step "frontend: dependency audit"
    (cd "$root/frontend" && npm audit)
fi

step "backend: uv sync --locked + pytest"
(
    cd "$root/backend"
    uv sync --locked
    uv run pytest -q
)

step "fixtures: independent verifier"
(
    cd "$root/fixtures/alerts"
    uv sync --locked
    uv run python verify.py
)

step "oracle probe: pytest"
(
    cd "$root/tools/oracle_probe"
    uv sync --locked
    uv run pytest -q
)

step "frontend: npm ci + build + vitest"
(
    cd "$root/frontend"
    npm ci --no-audit --no-fund
    npm run build
    npx vitest run
)

printf '\nCI passed\n'
