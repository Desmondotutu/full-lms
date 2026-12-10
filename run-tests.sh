#!/usr/bin/env bash
# ─────────────────────────────────────────────────────────────────────────────
# AviatoLMS test runner (Git Bash on Windows)
#
# Environment quirks this script handles (see TEST_FINDINGS.md §B9):
#
#   1. WeasyPrint DLL fix: the system GTK2 runtime
#      (C:\Program Files\GTK2-Runtime Win64\bin) ships ancient Pango/HarfBuzz
#      DLLs that SEGFAULT Python during PDF generation (transcript tests).
#      We prepend msys64's mingw64\bin so the modern DLLs win the load order.
#
#   2. PostgreSQL must run in the FOREGROUND from the scoop binaries:
#         cd ~/scoop/apps/postgresql/current/bin
#         postgres.exe -D "D:\Postgress\data" &
#      (`pg_ctl start` is broken on this machine: children crash with
#      error 487 / 0xC0000142, a Windows shared-memory DLL-rebasing issue.)
#      It listens on the port in .env (PGPORT).
#
#   3. Redis 7.4+ must be running (Redis 5 is too old for redis-py 8.x RESP3):
#         Start-Process 'D:\DevServices\redis7\Redis-7.4.11-Windows-x64-cygwin\redis-server.exe' -ArgumentList '--port','6379'
#
# Usage:  ./run-tests.sh [pytest args...]
#         ./run-tests.sh tests/security -q
#         ./run-tests.sh -q                      # full suite
# ─────────────────────────────────────────────────────────────────────────────
set -euo pipefail
cd "$(dirname "$0")"

# 1) WeasyPrint: modern Pango/HarfBuzz must come first on PATH
export PATH="/c/msys64/mingw64/bin:$PATH"

# Any local listener counts — netstat prints 127.0.0.1/[::1] as often as 0.0.0.0.
check_port() {
    netstat -ano 2>/dev/null | grep -q ":$1 .*LISTENING"
}

# 2) PostgreSQL — port comes from .env, the same value Django reads
PGPORT_VALUE=$(sed -n 's/^PGPORT=//p' .env 2>/dev/null | tr -d '\r' | head -1)
PGPORT_VALUE=${PGPORT_VALUE:-5432}
if ! check_port "$PGPORT_VALUE"; then
    echo "ERROR: PostgreSQL not listening on $PGPORT_VALUE (PGPORT in .env)." >&2
    echo "Start it in the foreground (pg_ctl is broken on this machine):" >&2
    echo '  cd ~/scoop/apps/postgresql/current/bin && postgres.exe -D "D:\Postgress\data" &' >&2
    exit 1
fi

# 3) Redis — port comes from REDIS_URL (Redis 5 is too old for redis-py 8.x RESP3)
REDIS_PORT_VALUE=$(sed -n 's#^REDIS_URL=.*:\([0-9][0-9]*\).*#\1#p' .env 2>/dev/null | tr -d '\r' | head -1)
REDIS_PORT_VALUE=${REDIS_PORT_VALUE:-6379}
if ! check_port "$REDIS_PORT_VALUE"; then
    echo "ERROR: Redis not listening on $REDIS_PORT_VALUE (REDIS_URL in .env)." >&2
    echo "Start it with:" >&2
    echo "  powershell -Command \"Start-Process 'D:\\DevServices\\redis7\\Redis-7.4.11-Windows-x64-cygwin\\redis-server.exe' -ArgumentList '--port','6379'\"" >&2
    exit 1
fi

echo "PostgreSQL :$PGPORT_VALUE OK, Redis :$REDIS_PORT_VALUE OK — running pytest..."
# Slow tests (non-vacuity guards) are skipped by default via addopts.
# Set RUN_SLOW=1 (or pass -m "slow or not slow") to include them.
if [ "${RUN_SLOW:-0}" = "1" ]; then
    exec .venv/Scripts/python -m pytest tests/ -m "slow or not slow" "$@"
else
    exec .venv/Scripts/python -m pytest tests/ "$@"
fi
