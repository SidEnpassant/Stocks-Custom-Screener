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

exec .venv/bin/python -m scanner.daily "$@"
