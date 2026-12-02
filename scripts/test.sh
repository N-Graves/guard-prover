#!/bin/bash
# Run guard-prover's own tests with node from nvm on PATH.
set -uo pipefail
cd "$(dirname "$0")/.."
[ -s "$HOME/.nvm/nvm.sh" ] && . "$HOME/.nvm/nvm.sh"
python3 -m unittest discover -s tests -v "$@"
