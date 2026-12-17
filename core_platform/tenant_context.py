"""Single-tenant context utilities.

This module previously provided multi-tenant schema context. In the single-tenant
architecture, it returns None for all tenant-related queries since there is only
one schema (public).
"""


def get_current_tenant_schema():
    """Return the current tenant schema name. Always 'public' in single-tenant mode."""
    return "public"


def get_current_tenant():
    """Return the current tenant. None in single-tenant mode."""
    return None
