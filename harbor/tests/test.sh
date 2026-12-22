#!/bin/bash
# Harbor verifier entrypoint for ClawHunt #23262 (CONCORD consensus library).
# In shared mode Harbor uploads this tests/ directory to /tests and runs the
# script in the task environment with the agent workspace at /app.
set -euo pipefail

TASK_ID="clawhunt-23262-concord"
TESTS_DIR="${TESTS_DIR:-/tests}"
APP_DIR="${APP_DIR:-/app}"
LOG_DIR="${VERIFIER_LOG_DIR:-/logs/verifier}"
VERIFIER="$TESTS_DIR/verifier/run_verifier.py"
mkdir -p "$LOG_DIR"

export PYTHONDONTWRITEBYTECODE=1
export PYTHONIOENCODING=utf-8

if [ ! -f "$VERIFIER" ]; then
  echo "verifier not found at $VERIFIER; writing reward 0" >&2
  echo 0 > "$LOG_DIR/reward.txt"
  echo "[$TASK_ID] reward: 0"
  exit 0
fi

set +e
python "$VERIFIER" \
  --submission "$APP_DIR" \
  --out "$LOG_DIR/rubric.json" \
  --reward-dir "$LOG_DIR"
status=$?
set -e

if [ "$status" -ne 0 ] || [ ! -f "$LOG_DIR/reward.txt" ]; then
  echo "verifier did not complete cleanly (status=$status); writing reward 0" >&2
  echo 0 > "$LOG_DIR/reward.txt"
fi

echo "[$TASK_ID] reward: $(cat "$LOG_DIR/reward.txt")"
