#!/bin/bash
# Dev setup for guard-prover's own tests: a venv with pytest, and vitest for its fixture.
set -euo pipefail
cd "$(dirname "$0")/.."
[ -d .venv ] || python3 -m venv .venv
.venv/bin/pip install -q pytest
[ -s "$HOME/.nvm/nvm.sh" ] && . "$HOME/.nvm/nvm.sh"
(cd fixtures/vitest && npm install --silent --no-audit --no-fund)
echo "ready: $(.venv/bin/pytest --version) / node $(node --version)"
