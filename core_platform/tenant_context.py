"""Removed in the single-tenant cleanup (29 Dec 2026).

This module previously returned a constant ``"public"`` schema name and
``None`` tenant for the multi-tenant era. Its only caller now builds
``AuthContext`` without tenant fields. Kept as a tombstone because the
snapshot push route cannot delete files; importing names from here
will fail loudly, which is the point.
"""
