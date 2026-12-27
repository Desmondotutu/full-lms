"""
Pytest fixtures for AviatoLMS test suite.

Single-app switch: the test database is a plain pytest-django database
(default migrations into the one 'public' schema) — no tenant schemas.
"""

import logging

import pytest
from django.core.cache import cache

logger = logging.getLogger(__name__)


def _reset_in_process_api_state():
    """Reset cross-test API state that used to live in Python memory.

    The login rate limiter and idempotency store are now cache-backed, so
    cache.clear() (above) resets them. The in-process dict stores were removed
    in the multi-worker fix (B3); this hook remains for any future module-level
    state and for LocMem-cache test runs.
    """
    from core_platform import api as core_api

    # Defensive: clear legacy dict stores if present (e.g. stale bytecode)
    for attr in ("_rate_limit_buckets", "_idempotency_store"):
        store = getattr(core_api, attr, None)
        if isinstance(store, dict):
            store.clear()


# ── Session-scoped DB setup ─────────────────────────────────────────────────────
# pytest-django's built-in `django_db_setup` creates the test database and
# runs the migration graph into the single 'public' schema. No tenant schema
# bootstrap exists anymore.


@pytest.fixture(scope="session", autouse=True)
def celery_eager_mode():
    """Run Celery tasks eagerly for the whole suite.

    flexicash.settings keeps CELERY_TASK_ALWAYS_EAGER=False (production
    runs real workers), but a test run must not need a broker or worker:
    ``.delay()``/``apply_async()`` execute the task body inline, so task
    logic is verified instead of skipped for want of a worker.
    ``task_eager_propagates`` makes a failing task fail its test loudly
    rather than vanish into an unread result.
    """
    from flexicash.celery import app as celery_app

    previous = (celery_app.conf.task_always_eager,
                celery_app.conf.task_eager_propagates)
    # Celery 5.6 resolves configuration through the uppercase settings names;
    # assigning the lowercase attributes (or update(task_always_eager=True))
    # silently no-ops, so eager mode never turned on. Use the uppercase keys.
    celery_app.conf.update(
        CELERY_TASK_ALWAYS_EAGER=True,
        CELERY_TASK_EAGER_PROPAGATES=True,
    )
    yield
    celery_app.conf.update(
        CELERY_TASK_ALWAYS_EAGER=previous[0],
        CELERY_TASK_EAGER_PROPAGATES=previous[1],
    )


# ── Per-test fixtures ───────────────────────────────────────────────────────

@pytest.fixture(autouse=True)
def clear_rate_limit_cache():
    """Clear DRF throttle counters between tests.

    The anon throttle ('60/hour') shares state across the whole test run via
    the configured cache backend, so tests that make many anonymous requests
    (login attempts, CSRF fetches) otherwise exhaust the budget and cause
    spurious 429s in later tests. Clearing the cache per test keeps each test
    independent regardless of execution order.
    """
    cache.clear()
    _reset_in_process_api_state()
    yield


# A fixed instant, deliberately not on a 60-second boundary, so the frozen
# window exercises the same `now % window` arithmetic a real clock would.
_FROZEN_RATE_LIMIT_NOW = 1_700_000_017


@pytest.fixture
def frozen_rate_limit_clock(monkeypatch):
    """
    Pin the clock the fixed-window rate limiters read.

    Both ``core_platform.api.check_rate_limit`` and
    ``core_platform.ferpa_guard._window_start`` derive their window from
    ``time.time()`` with a fixed alignment (``now - now % 60``). A test that
    fires more than sixty sequential requests can therefore *straddle a
    window boundary*: the counter key changes mid-run, the budget resets, and
    the request that was supposed to be refused is allowed. That makes the
    test pass or fail depending on what second of the minute it starts in —
    invisible on a fast run, flaky in a full suite.

    Freezing the clock keeps the real counter and the real arithmetic, and
    removes only the wall clock. The frozen module is injected into the two
    modules that read it rather than into :mod:`time` itself, so unrelated
    code keeps a ticking clock; monkeypatch restores it afterwards.
    """
    import types

    from core_platform import api as core_api
    from core_platform import ferpa_guard

    frozen = types.SimpleNamespace(
        time=lambda: _FROZEN_RATE_LIMIT_NOW,
        monotonic=lambda: _FROZEN_RATE_LIMIT_NOW,
    )
    monkeypatch.setattr(core_api, "time", frozen)
    monkeypatch.setattr(ferpa_guard, "time", frozen)
    return _FROZEN_RATE_LIMIT_NOW


@pytest.fixture
def request_factory():
    """Standard Django RequestFactory for view-level tests."""
    from django.test import RequestFactory
    return RequestFactory()


# ── Nightly pinned-clock mode ───────────────────────────────────────────────

# DRF's throttles capture `timer = time.time` as a class attribute. A builtin
# stored on a class does not bind when called (`self.timer()` -> `time.time()`),
# but a Python function does — and freezegun replaces that attribute with a
# Python function, so every throttled request dies with "fake_time() takes 0
# positional arguments but 1 was given". Wrapping the builtin in `staticmethod`
# keeps the call shape identical while making the attribute unrecognisable to
# the patch: throttling keeps using the real clock (infrastructure, not product
# time logic) and the rest of the app uses the pinned one.
def _defuse_throttle_clock_binding():
    import time

    try:
        from rest_framework.throttling import SimpleRateThrottle
    except Exception:  # pragma: no cover - DRF always present here
        return
    SimpleRateThrottle.timer = staticmethod(time.time)


_defuse_throttle_clock_binding()


def _nightly_clock_target():
    """Parse ``NIGHTLY_CLOCK=HH:MM`` into today's date at that local time."""
    import datetime as dt
    import os

    from django.utils import timezone

    raw = (os.environ.get("NIGHTLY_CLOCK") or "").strip()
    if not raw:
        return None
    try:
        hour, minute = (int(part) for part in raw.split(":", 1))
        if not (0 <= hour < 24 and 0 <= minute < 60):
            raise ValueError
    except Exception:
        raise RuntimeError(
            f"NIGHTLY_CLOCK must be HH:MM with 00-23:00-59, got {raw!r}"
        )
    return timezone.make_aware(
        dt.datetime.combine(timezone.localdate(), dt.time(hour, minute))
    )


@pytest.fixture(autouse=True)
def pinned_clock():
    """
    Opt-in clock pinning for the nightly off-hours run (``NIGHTLY_CLOCK=HH:MM``).

    The suite's wall-clock-dependent failures only surface at particular
    hours: the simulator board's teaching-day rollover at 20:00, the
    instructor declarations' 23:00 boundary, `now + N hours` straddling
    midnight, the maintenance records that only start at 06:00. A nightly
    run that merely happens late catches whichever of those its real hour
    trips; this pins the clock to the worst hour every night, so the whole
    class is exercised deterministically instead of by luck.

    ``tick=True`` starts every test at the pinned instant and lets the clock
    advance at real speed from there — intra-test monotonicity is preserved
    (`auto_now_add` ordering, throttle windows and cache timestamps all
    behave), while the *starting* wall clock is identical night after night.
    Regular runs and CI never set the variable and get the real clock; the
    runner is `nightly-tests.sh`.
    """
    target = _nightly_clock_target()
    if target is None:
        yield
        return

    from freezegun import freeze_time

    # pyotp's `now()` reads naive `datetime.now()` and converts with
    # `time.mktime` — the *machine's* local timezone (UTC+1 here), which
    # disagrees with Django's TIME_ZONE (UTC) the moment the clock is frozen:
    # the code is computed for an hour before the instant django_otp verifies
    # against, so every MFA test fails with "Invalid code". On a real clock
    # the naive-local round trip is self-consistent, which is why this only
    # shows up pinned. Reading aware UTC is what a real authenticator does.
    import datetime as dt

    import pyotp.totp as pyotp_totp

    _original_now = pyotp_totp.TOTP.now

    def _utc_now(self):
        return self.generate_otp(self.timecode(dt.datetime.now(dt.timezone.utc)))

    pyotp_totp.TOTP.now = _utc_now
    try:
        with freeze_time(target, tick=True):
            yield
    finally:
        pyotp_totp.TOTP.now = _original_now
