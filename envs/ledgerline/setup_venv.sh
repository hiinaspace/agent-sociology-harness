#!/usr/bin/env bash
# Build the shared, read-only test venv that the agent sandbox puts on PATH.
# The sandbox has no network, so pytest has to exist before any run starts.
# Idempotent: does nothing if the venv already has the pinned pytest.
set -euo pipefail

VENV="${LEDGERLINE_VENV:-$HOME/.cache/agent-sociology/venv-ledgerline}"
PYTEST_VERSION="9.1.1"

if [ -x "$VENV/bin/python" ] \
    && "$VENV/bin/python" -c "import pytest, sys; sys.exit(pytest.__version__ != '$PYTEST_VERSION')" 2>/dev/null; then
    echo "venv already at $VENV (pytest $PYTEST_VERSION)"
else
    mkdir -p "$(dirname "$VENV")"
    uv venv --clear --python /usr/bin/python3 "$VENV"
    uv pip install --python "$VENV/bin/python" "pytest==$PYTEST_VERSION"
fi

"$VENV/bin/python" --version
"$VENV/bin/python" -m pytest --version
