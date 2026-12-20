"""Unit tests for aviation.services.institutions.resolve_write_institution.

The helper is the single definition of where an aviation write lands when
the caller does not name an institution. These tests pin down its refusal
contract (never returns None; raises ValidationError when the tenant has
no institution at all) and its precedence order (explicit id, then
fallback, then the tenant's first institution).
"""
import uuid

import pytest
from django.http import Http404
from rest_framework.exceptions import ValidationError

from aviation.services.institutions import resolve_write_institution

REFUSAL = "No institution exists for this test write."


def _make_institution(prefix):
    from academic.models.institution import Institution

    return Institution.objects.create(
        name=f"{prefix} {uuid.uuid4().hex[:6]}",
        short_name=f"{prefix[:2]}{uuid.uuid4().hex[:4]}",
    )


@pytest.mark.django_db
class TestResolveWriteInstitution:
    def test_empty_tenant_refuses_with_message(self):
        """No institution exists anywhere and nothing names one — the
        helper must refuse, never return None."""
        with pytest.raises(ValidationError) as excinfo:
            resolve_write_institution(refusal=REFUSAL)
        assert REFUSAL in str(excinfo.value.detail)

    def test_tenant_with_one_institution_returns_it(self, db):
        institution = _make_institution("Rescue Academy")
        resolved = resolve_write_institution(refusal=REFUSAL)
        assert resolved.pk == institution.pk

    def test_fallback_wins_over_first_institution(self, db):
        first = _make_institution("First Academy")
        campus = _make_institution("Campus Academy")
        resolved = resolve_write_institution(
            fallback=campus, refusal=REFUSAL)
        assert resolved.pk == campus.pk
        assert resolved.pk != first.pk

    def test_explicit_id_wins_over_fallback(self, db):
        campus = _make_institution("Campus Academy")
        wanted = _make_institution("Wanted Academy")
        resolved = resolve_write_institution(
            explicit_id=wanted.pk, fallback=campus, refusal=REFUSAL)
        assert resolved.pk == wanted.pk

    def test_unknown_explicit_id_raises_http404(self, db):
        """An explicit id that names nothing raises Http404, matching the
        inline get_object_or_404 behavior this helper replaced."""
        _make_institution("Rescue Academy")
        with pytest.raises(Http404):
            resolve_write_institution(
                explicit_id=10_000_000, refusal=REFUSAL)

    def test_falsy_fallback_is_ignored_not_error(self, db):
        """A fallback of None (e.g. an aircraft type with no campus) must
        fall through to the tenant's first institution, not refuse."""
        institution = _make_institution("Rescue Academy")
        resolved = resolve_write_institution(fallback=None, refusal=REFUSAL)
        assert resolved.pk == institution.pk
