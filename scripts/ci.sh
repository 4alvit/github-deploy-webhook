#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
if [[ "${1:-}" == security || "${1:-}" == bandit ]]; then
  uvx --from bandit==1.8.6 bandit -r . -lll -x .git,.venv,.venv-ci,tests,scripts/release.py,scripts/release_control.py
  if [[ "${1:-}" == security ]]; then
    command -v trivy >/dev/null || { echo 'Trivy is required for the complete local security gate.' >&2; exit 1; }
    trivy fs --scanners vuln,secret,misconfig --severity HIGH,CRITICAL --exit-code 1 --skip-dirs .git,.venv,.venv-ci,release-dist,dist,build .
  fi
  exit 0
fi
uv venv .venv-ci --python "${CI_PYTHON_VERSION:-3.12}" --allow-existing
uv pip sync --python .venv-ci/bin/python --require-hashes requirements-ci.lock
.venv-ci/bin/python -m compileall -q app tests
.venv-ci/bin/python -m unittest discover -s tests -v
