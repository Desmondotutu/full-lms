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
#      It listens on port 5433 (matches .env).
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

check_port() {
    netstat -ano 2>/dev/null | grep -q "0.0.0.0:$1 .*LISTENING"
}

# 2) PostgreSQL on 5433
if ! check_port 5433; then
    echo "ERROR: PostgreSQL not listening on 5433." >&2
    echo "Start it in the foreground (pg_ctl is broken on this machine):" >&2
    echo '  cd ~/scoop/apps/postgresql/current/bin && postgres.exe -D "D:\Postgress\data" &' >&2
    exit 1
fi

# 3) Redis on 6379
if ! check_port 6379; then
    echo "ERROR: Redis not listening on 6379." >&2
    echo "Start it with:" >&2
    echo "  powershell -Command \"Start-Process 'D:\\DevServices\\redis7\\Redis-7.4.11-Windows-x64-cygwin\\redis-server.exe' -ArgumentList '--port','6379'\"" >&2
    exit 1
fi

echo "PostgreSQL :5433 OK, Redis :6379 OK — running pytest..."
exec .venv/Scripts/python -m pytest tests/ "$@"
