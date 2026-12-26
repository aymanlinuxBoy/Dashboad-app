#!/bin/sh
# Offline checks for both dashboard releases. Run from any directory.
set -eu
cd "$(dirname "$0")/.."

if [ ! -x v2/backend/.venv/bin/python ] || [ ! -d v2/frontend/node_modules ]; then
  echo "Install the dependencies in v2/frontend/README.md first." >&2
  exit 1
fi

echo "Shared providers and original dashboard"
v2/backend/.venv/bin/python app-v2.py --help >/dev/null
v2/backend/.venv/bin/python -m unittest discover -s tests

echo "React dashboard API"
# The parity tests exercise the default entry page, even in a preview shell.
(unset FRONTEND_DIST && cd v2/backend && .venv/bin/python -m unittest discover -s tests)

echo "React lint, tests and production build"
(cd v2/frontend && npm run check)
