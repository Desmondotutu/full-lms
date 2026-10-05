"""
Type-certificate scheduling gate (Sprint 7 task 3; consumed by Sprint 10).

``assert_can_fly`` is the one function the scheduler calls before booking a
pilot onto an aircraft type: no certificate, an expired one, a revoked one,
or one whose validity window has not opened yet are all refusals — a lapsed
certificate must be as good as no certificate, and the refusal message says
why so a dispatcher can act on it without a lookup.
"""

from __future__ import annotations

from datetime import date
from typing import Any, Optional

from django.utils import timezone

from aviation.models import AircraftType, AircraftTypeCertificate


class TypeCertificateError(Exception):
    """Raised when a pilot may not act on an aircraft type."""

    def __init__(self, pilot: Any, aircraft_type: AircraftType, reason: str):
        self.pilot = pilot
        self.aircraft_type = aircraft_type
        self.reason = reason
        super().__init__(
            f"{getattr(pilot, 'email', pilot)} may not act on "
            f"{aircraft_type.code}: {reason}"
        )


def certificate_for(pilot: Any, aircraft_type: AircraftType,
                    *, at: Optional[date] = None) -> Optional[AircraftTypeCertificate]:
    """The pilot's certificate record for this type, or None."""
    return AircraftTypeCertificate.objects.filter(
        pilot=pilot, aircraft_type=aircraft_type,
    ).first()


def can_act_on_type(pilot: Any, aircraft_type: AircraftType,
                    *, at: Optional[date] = None) -> tuple[bool, str]:
    """(ok, reason) — the answer and, when refused, the dispatcher-facing why."""
    cert = certificate_for(pilot, aircraft_type)
    if cert is None:
        return False, "no certificate on record for this aircraft type"
    if cert.revoked:
        return False, "certificate has been revoked"
    when = at or timezone.localdate()
    if cert.issued_on > when:
        return False, f"certificate is not valid until {cert.issued_on}"
    if cert.expires_on is not None and cert.expires_on < when:
        return False, f"certificate expired {cert.expires_on}"
    return True, "certificated"


def assert_can_act_on_type(pilot: Any, aircraft_type: AircraftType,
                           *, at: Optional[date] = None) -> AircraftTypeCertificate:
    """Return the certificate or raise :class:`TypeCertificateError`."""
    ok, reason = can_act_on_type(pilot, aircraft_type, at=at)
    if not ok:
        raise TypeCertificateError(pilot, aircraft_type, reason)
    return certificate_for(pilot, aircraft_type)
