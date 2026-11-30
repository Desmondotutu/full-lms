"""
Where a write belongs — the one shared default-institution rule.

Several aviation write paths must pick the institution a record is filed
under when the caller does not name one. They used to reach for
``Institution.objects.first()`` with their own ``None`` check and their
own refusal message; this module is now the single definition of both the
rule and the refusal.

Note the deliberate contrast with read scoping: ``simulator_views``'s
``_institution()`` (list filters) refuses to guess a campus for the same
reason this helper exists — but a *write* must land somewhere, so here
the tenant's first institution is the last resort, and an empty tenant is
an explicit refusal rather than a silent ``None``.
"""

from django.shortcuts import get_object_or_404
from rest_framework.exceptions import ValidationError

from academic.models.institution import Institution


def resolve_write_institution(
    *,
    explicit_id=None,
    fallback=None,
    refusal="No institution exists for this write.",
):
    """Resolve the institution a write should be filed under.

    Order of precedence:

    1. ``explicit_id`` — an id the caller supplied (body or query
       string). An unknown id raises ``Http404``, exactly like the inline
       ``get_object_or_404`` calls this replaces.
    2. ``fallback`` — an institution derived from the payload itself,
       e.g. the campus an aircraft type is registered with.
    3. the tenant's first institution.

    Refusal contract: this function either returns an ``Institution`` or
    raises ``ValidationError(refusal)`` (HTTP 400) — it never returns
    ``None``, so callers cannot forget the empty-tenant case. The refusal
    fires only when nothing names an institution *and* the tenant has no
    institution at all, and the caller-supplied ``refusal`` message names
    the operation ("...to schedule into.", "...to register risks in."),
    so the client learns what could not be done.
    """
    if explicit_id:
        return get_object_or_404(Institution, pk=explicit_id)
    institution = fallback or Institution.objects.first()
    if institution is None:
        raise ValidationError(refusal)
    return institution
