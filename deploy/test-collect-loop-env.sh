#!/bin/bash
# Regression guard for monitor-collect-loop.sh.
#
# Guards the exact bug that silently killed a Synology node's ingest for 15
# days: the loop sourced the env file without `set -a`, so collect-linux.py
# (which reads os.environ) got nothing and exited with
# "MONITOR_URL / MONITOR_TOKEN / MONITOR_SERVER_KEY required" every minute.
#
# Usage: ./deploy/test-collect-loop-env.sh
set -eu

here="$(cd "$(dirname "$0")" && pwd)"
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT

printf 'MONITOR_URL=http://example:5850/api/ingest\n' > "$tmp/env"

# Pull the real source line out of loop.sh so this test tracks the shipped code.
line="$(grep -F '. "$ENV_FILE"' "$here/monitor-collect-loop.sh")"
[ -n "$line" ] || { echo "FAIL: no env-source line found in monitor-collect-loop.sh"; exit 1; }

# printenv only sees exported vars -- exactly the semantics under test.
got="$(ENV_FILE="$tmp/env" bash -c "$line; printenv MONITOR_URL || echo NOT_EXPORTED")"

if [ "$got" = "http://example:5850/api/ingest" ]; then
  echo "PASS: loop.sh exports env vars to the collector child process"
else
  echo "FAIL: env vars not exported (got: $got)"
  echo "      the source line must be wrapped in 'set -a ... set +a'"
  exit 1
fi
