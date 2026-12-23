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
# browser verification writes audit events, so audit_events is truncated and
# Redis flushed for a clean baseline. After the run the demo seed is re-applied
# so the morning browser session has its state back (the tests/ai fixtures
# clear the seeded AI operations rows).
#
# Single schema (ADR-002): there is no `test` schema to enter and no tenant to
# provision, so the pre-flight truncates the one `public.audit_events` table and
# the post-run seed takes no schema argument.
#
# Usage:   ./nightly-tests.sh [HH:MM]      # default 23:30
#
# Schedule (Windows Task Scheduler, current user, 01:00 local — adjust the
# bash path to this machine's Git for Windows install):
#
#   schtasks /Create /SC DAILY /ST 01:00 /TN "AviatoLMS nightly tests" /TR
#     "\"C:\Program Files\Git\bin\bash.exe\" -lc \"cd /d/full-lms/full-lms/flexicash-saas && ./nightly-tests.sh\""
#
# Logs land in logs/nightly/; the script exits non-zero when the suite fails or
# the post-run seed does (exit 1 = tests, 2 = pre-flight, 3 = seed), which is
# what the scheduler's Last Run Result shows.
# ─────────────────────────────────────────────────────────────────────────────
set -uo pipefail
cd "$(dirname "$0")"

export PATH="/c/msys64/mingw64/bin:$PATH"
export PYTHONIOENCODING=utf-8
export DJANGO_SETTINGS_MODULE=flexicash.settings

CLOCK="${1:-23:30}"
export NIGHTLY_CLOCK="$CLOCK"

# Any local listener counts — netstat prints 127.0.0.1/[::1] as often as 0.0.0.0.
check_port() {
    netstat -ano 2>/dev/null | grep -q ":$1 .*LISTENING"
}

# PostgreSQL — port comes from .env, the same value Django reads
PGPORT_VALUE=$(sed -n 's/^PGPORT=//p' .env 2>/dev/null | tr -d '\r' | head -1)
PGPORT_VALUE=${PGPORT_VALUE:-5432}
if ! check_port "$PGPORT_VALUE"; then
    echo "ERROR: PostgreSQL not listening on $PGPORT_VALUE (PGPORT in .env)." >&2
    echo "Start it in the foreground (pg_ctl is broken on this machine):" >&2
    echo '  cd ~/scoop/apps/postgresql/current/bin && postgres.exe -D "D:\Postgress\data" &' >&2
    exit 2
fi
# Redis — port comes from REDIS_URL
REDIS_PORT_VALUE=$(sed -n 's#^REDIS_URL=.*:\([0-9][0-9]*\).*#\1#p' .env 2>/dev/null | tr -d '\r' | head -1)
REDIS_PORT_VALUE=${REDIS_PORT_VALUE:-6379}
if ! check_port "$REDIS_PORT_VALUE"; then
    echo "ERROR: Redis not listening on $REDIS_PORT_VALUE (REDIS_URL in .env)." >&2
    exit 2
fi

mkdir -p logs/nightly
STAMP="$(date +%Y-%m-%d_%H%M)"
LOG="logs/nightly/${STAMP}_clock-${CLOCK/:/}.log"

echo "── AviatoLMS nightly run — clock pinned to ${CLOCK} ──"
echo "log: ${LOG}"

# 1) Clean baseline: browser verification writes audit events.
#    The table name comes from the model, so it cannot drift from the ORM.
.venv/Scripts/python.exe - <<'PY' >>"$LOG" 2>&1
import os, sys, django
sys.path.insert(0, os.getcwd())
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "flexicash.settings")
django.setup()
from django.db import connection
from communications.models import AuditEvent
with connection.cursor() as c:
    c.execute(f"TRUNCATE {AuditEvent._meta.db_table} RESTART IDENTITY CASCADE")
print("pre-flight: audit_events truncated")
PY
.venv/Scripts/python.exe -c "import redis; redis.Redis(host='127.0.0.1', port=$REDIS_PORT_VALUE, db=0, socket_connect_timeout=3).flushdb(); print('pre-flight: redis flushed')" >>"$LOG" 2>&1

# 2) The suite, with the clock pinned for every test.
START="$(date +%s)"
.venv/Scripts/python.exe -m pytest tests/ -q -p no:randomly --tb=line -m "slow or not slow" >"$LOG.body" 2>&1
RC=$?
END="$(date +%s)"
cat "$LOG.body" >>"$LOG"
rm -f "$LOG.body"

# 3) Restore the demo data for the morning. A failed reseed is not best
#    effort: the morning browser session opens on this data, so a suite that
#    passed is not a green night if the seed that follows it did not.
#    --allow-demo-data: this dev database is exactly the disposable demo
#    target the seed's production guard wants named explicitly, whatever
#    DEBUG happens to be in .env.
.venv/Scripts/python.exe manage.py seed_tenant_data --allow-demo-data >>"$LOG" 2>&1
SEED_RC=$?
if [ "$SEED_RC" -eq 0 ]; then
    SEED_STATUS="ok"
    echo "post-run: demo seed re-applied" >>"$LOG"
else
    SEED_STATUS="FAILED (exit $SEED_RC)"
    echo "post-run: ERROR - seed failed (exit $SEED_RC); re-run seed_tenant_data" >>"$LOG"
    # 3 = the suite passed but the seed did not (see the header).
    if [ "$RC" -eq 0 ]; then
        RC=3
    fi
fi

MINUTES=$(( (END - START) / 60 ))
SUMMARY="$(grep -E '[0-9]+ (passed|failed|error)' "$LOG" | tail -1)"
echo "──────────────────────────────────────────────"
echo "clock      : ${CLOCK} (pinned for every test)"
echo "duration   : ~${MINUTES} min"
echo "result     : ${SUMMARY:-<no summary line>}"
echo "seed       : ${SEED_STATUS}"
echo "exit code  : ${RC}"
echo "log        : ${LOG}"
echo "──────────────────────────────────────────────"
exit "$RC"
