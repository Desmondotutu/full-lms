"""Single-tenant context utilities — kept deliberately (P3 item 9).

This module previously provided multi-tenant schema context. It survives
the tenant-remnant cleanup because it is load-bearing: callers outside
this cleanup's ownership (``academic.api.views`` course creation) feed
``get_current_tenant_schema()`` into ``AuthContext.tenant_schema``, where
the ``"public"`` value is the feature-flag / policy scope key. Removing
it means changing those callers and the scope semantics, not just
deleting a remnant — so it stays, returning the one schema there is.

(The sibling ``tenant_telemetry`` module did not survive: its log filter
only stamped ``record.tenant_schema='public'``, no formatter read it,
and its middleware was never installed.)
"""


def get_current_tenant_schema():
    """Return the current tenant schema name. Always 'public' in single-tenant mode."""
    return "public"


def get_current_tenant():
    """Return the current tenant. None in single-tenant mode."""
    return None