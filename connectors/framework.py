"""
Phase 4 Sprint 22 — connector framework.

The framework is deliberately small: an adapter declares the capabilities
it implements and a normalised ``sync`` result; everything above adapters
(the API, the audit trail, the reconciliation report) works only in
those terms. Adding Banner tomorrow means adding a class, not touching
the framework — the same seam discipline as ``standards.tool_adapters``
and ``ai.ops``.
"""

from dataclasses import dataclass, field
from typing import Any, Callable, Optional


class ConnectorError(Exception):
    """Refusal-shaped base: code + human detail + remediation."""

    def __init__(self, detail: str, *, code: str = "connector_error",
                 remediation: Optional[dict] = None):
        super().__init__(detail)
        self.detail = detail
        self.code = code
        self.remediation = remediation or {}


class NotAuthorised(ConnectorError):
    def __init__(self, system: str):
        super().__init__(
            f"{system} is not authorised for this tenant.",
            code="not_authorised",
            remediation={"action": "authorise_account", "system": system})


class CapabilityUnsupported(ConnectorError):
    def __init__(self, system: str, capability: str,
                 capabilities: tuple):
        super().__init__(
            f"{system} does not support {capability!r}.",
            code="capability_unsupported",
            remediation={"system": system,
                         "capabilities": list(capabilities)})


@dataclass(frozen=True)
class Change:
    """One normalised row from a sync, vendor vocabulary removed."""

    external_id: str
    entity: str                     # course|offering|enrollment|certificate|task…
    platform_key: str               # field name the mapping resolves to
    platform_value: Any
    action: str = "upsert"          # upsert|delete


@dataclass
class SyncResult:
    changes: list = field(default_factory=list)
    skipped: list = field(default_factory=list)

    @property
    def change_count(self) -> int:
        return len(self.changes)

    def summary(self) -> dict:
        return {"changes": self.change_count, "skipped": len(self.skipped)}


class ConnectorAdapter:
    """Base class. Subclasses declare ``system`` and ``capabilities``."""

    system: str = ""
    capabilities: tuple = ()

    def __init__(self, connector_row):
        self.row = connector_row

    # -- contract ----------------------------------------------------------

    def sync(self, *, direction: str, entity: str) -> SyncResult:
        """Pull (external→platform) or push (platform→external)."""
        raise NotImplementedError

    # -- shared refusals ---------------------------------------------------

    def _require_authorised(self):
        if not self.row.is_authorised:
            raise NotAuthorised(self.row.get_system_display())

    def _require_capability(self, capability: str):
        if capability not in self.capabilities:
            raise CapabilityUnsupported(
                self.row.get_system_display(), capability, self.capabilities)


_ADAPTERS: dict[str, type] = {}


def register_adapter(cls: type) -> type:
    _ADAPTERS[cls.system] = cls
    return cls


def get_adapter(connector_row) -> ConnectorAdapter:
    """Loud registry: an authorised system with no adapter is 502."""
    cls = _ADAPTERS.get(connector_row.system)
    if cls is None:
        label = getattr(connector_row, "label", None) \
            or connector_row.get_system_display()
        raise ConnectorError(
            f"No adapter is installed for '{label}'.",
            code="adapter_missing",
            remediation={"action": "install_adapter",
                         "system": connector_row.system})
    return cls(connector_row)


def adapter_systems() -> list[str]:
    return sorted(_ADAPTERS)
