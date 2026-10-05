#!/usr/bin/env bash
# ─────────────────────────────────────────────────────────────────────────────
# AviatoLMS nightly test run, pinned to an off-hours clock
#
# Why: the suite's wall-clock-dependent failures only surface at particular
# hours (TEST_FINDINGS.md §6x) — the simulator board's teaching-day rollover
# at 20:00, instructor declarations' 23:00 boundary, `now + N hours` straddling
# midnight, maintenance records that start at 06:00. This run pins the clock
# (NIGHTLY_CLOCK, default 23:30 — the hour that trips every known trap) and
# exercises the whole suite there, deterministically, every night.
#
# Pre-flight mirrors the regression procedure in TEST_FINDINGS.md §6v/§6x:
# browser verification writes into the `test` schema, so audit_events is
# truncated and Redis flushed for a clean baseline. After the run the demo
# seed is re-applied so the morning browser session has its state back
# (the tests/ai fixtures clear the seeded AI operations rows).
#
# Usage:   ./nightly-tests.sh [HH:MM]      # default 23:30
#
# Schedule (Windows Task Scheduler, current user, 01:00 local — adjust the
# bash path to this machine's Git for Windows install):
#
#   schtasks /Create /SC DAILY /ST 01:00 /TN "AviatoLMS nightly tests" /TR
#     "\"C:\Program Files\Git\bin\bash.exe\" -lc \"cd /d/full-lms/full-lms/flexicash-saas && ./nightly-tests.sh\""
#
# Logs land in logs/nightly/; the script exits non-zero when the suite fails,
# which is what the scheduler's Last Run Result shows.
# ─────────────────────────────────────────────────────────────────────────────
set -uo pipefail
cd "$(dirname "$0")"

export PATH="/c/msys64/mingw64/bin:$PATH"
export PYTHONIOENCODING=utf-8
export DJANGO_SETTINGS_MODULE=flexicash.settings

CLOCK="${1:-23:30}"
export NIGHTLY_CLOCK="$CLOCK"

check_port() {
    netstat -ano 2>/dev/null | grep -q "0.0.0.0:$1 .*LISTENING"
}

if ! check_port 5433; then
    echo "ERROR: PostgreSQL not listening on 5433." >&2
    echo "Start it in the foreground (pg_ctl is broken on this machine):" >&2
    echo '  cd ~/scoop/apps/postgresql/current/bin && postgres.exe -D "D:\Postgress\data" &' >&2
    exit 2
fi
if ! check_port 6379; then
    echo "ERROR: Redis not listening on 6379. Start redis-server on port 6379." >&2
    exit 2
fi

mkdir -p logs/nightly
STAMP="$(date +%Y-%m-%d_%H%M)"
LOG="logs/nightly/${STAMP}_clock-${CLOCK/:/}.log"

echo "── AviatoLMS nightly run — clock pinned to ${CLOCK} ──"
echo "log: ${LOG}"

# 1) Clean baseline: browser verification writes into the test schema.
.venv/Scripts/python.exe - <<'PY' >>"$LOG" 2>&1
import os, sys, django
sys.path.insert(0, os.getcwd())
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "flexicash.settings")
django.setup()
from django.db import connection
connection.set_schema("test")
with connection.cursor() as c:
    c.execute("TRUNCATE test.audit_events RESTART IDENTITY CASCADE")
print("pre-flight: audit_events truncated")
PY
.venv/Scripts/python.exe -c "import redis; redis.Redis(host='127.0.0.1', port=6379, db=0, socket_connect_timeout=3).flushdb(); print('pre-flight: redis flushed')" >>"$LOG" 2>&1

# 2) The suite, with the clock pinned for every test.
START="$(date +%s)"
.venv/Scripts/python.exe -m pytest tests/ -q -p no:randomly --tb=line >"$LOG.body" 2>&1
RC=$?
END="$(date +%s)"
cat "$LOG.body" >>"$LOG"
rm -f "$LOG.body"

# 3) Restore the demo tenant for the morning (best effort).
if .venv/Scripts/python.exe manage.py seed_tenant_data --schema=test >>"$LOG" 2>&1; then
    echo "post-run: demo seed re-applied" >>"$LOG"
else
    echo "post-run: WARNING - seed failed; re-run seed_tenant_data --schema=test" >>"$LOG"
fi

MINUTES=$(( (END - START) / 60 ))
SUMMARY="$(grep -E '[0-9]+ (passed|failed|error)' "$LOG" | tail -1)"
echo "──────────────────────────────────────────────"
echo "clock      : ${CLOCK} (pinned for every test)"
echo "duration   : ~${MINUTES} min"
echo "result     : ${SUMMARY:-<no summary line>}"
echo "exit code  : ${RC}"
echo "log        : ${LOG}"
echo "──────────────────────────────────────────────"
exit "$RC"
