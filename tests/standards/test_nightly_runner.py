"""Contract test for nightly-tests.sh exit codes.

The nightly runner reseeds the demo data after the suite. A night where the
suite passed but the seed did not must not report exit 0, or the scheduler's
Last Run Result looks green over missing demo data. That branch only runs when
the seed fails, so it is proved here with a stand-in interpreter instead of
being assumed from the passing path.

The runner is copied into a temporary directory and gets a `.venv/Scripts/
python.exe` stand-in: it reports a passing suite for pytest and a failing seed
for `manage.py seed_tenant_data`. No test database and no real seed run.
"""

import os
import shutil
import socket
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
RUNNER = REPO_ROOT / "nightly-tests.sh"


def _posix_bash():
    """Git for Windows or MSYS bash — not the WSL stub in System32."""
    for candidate in (
        Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Git" / "bin" / "bash.exe",
        Path(r"C:\msys64\usr\bin\bash.exe"),
    ):
        if candidate.exists():
            return candidate
    return None


# The runner is a Windows wrapper: it calls netstat and .venv/Scripts/python.exe.
BASH = _posix_bash() if sys.platform == "win32" else None
pytestmark = pytest.mark.skipif(
    BASH is None or shutil.which("netstat") is None,
    reason="nightly-tests.sh targets Windows (netstat, .venv/Scripts, Git bash)",
)

# Stand-in for the app interpreter. The seed fails; everything else succeeds,
# including the pre-flight heredoc and redis flush, which the runner ignores.
STAND_IN = """#!/bin/sh
case "$*" in
  *"manage.py seed_tenant_data"*) echo "seed: simulated failure" >&2; exit 1 ;;
  *"-m pytest"*) echo "2642 passed, 0 failed in 1.20s"; exit 0 ;;
  *) exit 0 ;;
esac
"""


@pytest.fixture
def listening_port():
    """A local port that netstat reports as LISTENING for the pre-flight check."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    sock.listen(1)
    try:
        yield sock.getsockname()[1]
    finally:
        sock.close()


def test_seed_failure_after_passing_suite_exits_3(tmp_path, listening_port):
    runner = tmp_path / "nightly-tests.sh"
    shutil.copyfile(RUNNER, runner)

    # One listener serves both checks; the runner only asks whether the port is open.
    (tmp_path / ".env").write_text(
        f"PGPORT={listening_port}\nREDIS_URL=redis://127.0.0.1:{listening_port}/0\n",
        encoding="utf-8",
    )

    shim = tmp_path / ".venv" / "Scripts" / "python.exe"
    shim.parent.mkdir(parents=True)
    shim.write_text(STAND_IN, encoding="utf-8", newline="\n")

    proc = subprocess.run(
        [str(BASH), "nightly-tests.sh"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=180,
    )
    out = proc.stdout + proc.stderr

    assert proc.returncode == 3, out
    assert "2642 passed" in out
    assert "seed       : FAILED (exit 1)" in out
    assert "exit code  : 3" in out

    log = next((tmp_path / "logs" / "nightly").glob("*.log"))
    log_text = log.read_text(encoding="utf-8", errors="replace")
    assert "post-run: ERROR - seed failed (exit 1)" in log_text
