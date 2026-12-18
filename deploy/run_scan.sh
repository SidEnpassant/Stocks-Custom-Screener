#!/usr/bin/env bash
# Evening scan: download the day, store it, classify it (BUILD_SPEC section 13).
# The Linux twin of run_scan.bat. Exit code 2 means NSE has not published the
# day's file yet; the timer simply fires again later and the scan is idempotent.
set -euo pipefail
cd "$(dirname "$(readlink -f "$0")")/.."

if [ ! -x .venv/bin/python ]; then
  echo "No .venv found. Run:" >&2
  echo "  python -m venv .venv && .venv/bin/pip install -r requirements.lock.txt" >&2
  exit 1
fi

# The scan's own exit code is what the timer reads, so it is captured and
# re-raised: 2 ("not published yet") must survive the housekeeping below.
set +e
.venv/bin/python -m scanner.daily "$@"
status=$?
set -e

# Drop intraday tick files past [intraday].keep_days. Nothing else calls this,
# and the recorder is a long-running process that should not be doing cleanup.
# Never allowed to change the scan's verdict.
.venv/bin/python -m scanner.intraday --prune || true

exit $status
