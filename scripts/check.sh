#!/usr/bin/env bash
# All gates that must pass before a milestone is called done.
set -euo pipefail
cd "$(dirname "$0")/.."
uv run ruff format --check .
uv run ruff check .
uv run mypy src tests
uv run pytest --cov=opportunity_atlas --cov-report=term-missing:skip-covered
uv run bandit -c pyproject.toml -r src -q
uv export --no-dev --no-emit-project --format requirements-txt --no-hashes -q > /tmp/atlas-req.txt
uv run pip-audit -r /tmp/atlas-req.txt --progress-spinner off
