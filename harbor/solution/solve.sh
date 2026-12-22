#!/bin/bash
# Reference solution entrypoint (Harbor oracle agent).
# Harbor copies solution/ to /solution and runs this script in the task workdir.
set -euo pipefail

SOLUTION_DIR="${SOLUTION_DIR:-/solution}"
APP_DIR="${APP_DIR:-/app}"

cp -r "$SOLUTION_DIR/concord/." "$APP_DIR/concord/"
cp "$SOLUTION_DIR/tests/test_optimized.py" "$APP_DIR/tests/test_optimized.py"

echo "CONCORD reference solution applied to $APP_DIR"
