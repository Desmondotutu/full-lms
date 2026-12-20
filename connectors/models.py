"""
Phase 4 Sprint 22 — connector framework & Monday.com.
"""

from django.conf import settings
from django.db import models


class ExternalConnector(models.Model):
    """
    One institution credential for one external system.

    Mirrors ``standards.ToolConnector``'s shape deliberately: the record
    says *that* a grant exists, never *how to use it* — tokens live in the
    tenant's secret store, and ``settings_json`` holds non-secret
    configuration (a board id, a SIS base URL, a column map).

    ``systems.System`` is the closed vocabulary of integrable systems. A
    connector for a system outside it is refused at the API layer with a
    400 naming the known set — the same loud-refusal rule the standards
    sprint set for vendor adapters.
    """

    class System(models.TextChoices):
        MONDAY = "monday", "Monday.com"
        BANNER = "banner", "Ellucian Banner"
        PEOPLESOFT = "peoplesoft", "Oracle PeopleSoft Campus"
        WORKDAY_STUDENT = "workday_student", "Workday Student"
        SAP = "sap", "SAP S/4HANA"
        ORACLE_ERP = "oracle_erp", "Oracle Fusion Cloud"
        DYNAMICS = "dynamics365", "Microsoft Dynamics 365"
        FLIGHTLOGGER = "flightlogger", "FlightLogger"
        LEON = "leon", "Leon Software"
        CREWDOX = "crewdox", "CrewDox"
        BAMBOOHR = "bamboohr", "BambooHR"
        SUCCESSFACTORS = "successfactors", "SAP SuccessFactors"
        AZURE_AD = "azure_ad", "Microsoft Entra ID"
        OKTA = "okta", "Okta"
        GOOGLE_WORKSPACE = "google_workspace", "Google Workspace"
        SHIBBOLETH = "shibboleth", "Shibboleth"

    system = models.CharField(max_length=40, choices=System.choices)
    label = models.CharField(max_length=100, blank=True)
    is_authorised = models.BooleanField(default=False)
    settings_json = models.JSONField(default=dict, blank=True)
    last_sync_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["system"],
                                    name="uniq_external_connector_per_system"),
        ]

    def __str__(self):
        return f"{self.get_system_display()} ({'authorised' if self.is_authorised else 'not authorised'})"


class SyncMapping(models.Model):
    """
    A column/field map for one connector: external field → platform entity.

    Stored per connector because the map *is* the institution's decision
    from the mapping workshop; regenerating it silently would sync the
    wrong columns with no error anywhere.
    """

    connector = models.ForeignKey(
        ExternalConnector, on_delete=models.CASCADE, related_name="mappings")
    external_entity = models.CharField(max_length=80)   # e.g. board / object
    external_field = models.CharField(max_length=80)
    platform_entity = models.CharField(max_length=80)   # course|offering|certificate…
    platform_field = models.CharField(max_length=80)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["connector", "external_entity", "external_field"],
                name="uniq_mapping_per_external_field"),
        ]


class SyncedExternalItem(models.Model):
    """
    Where a pulled external item lands when it has no native platform row.

    Monday board items are not courses or certificates; inventing rows in
    those tables on a vendor's say-so would be worse than storing them.
    This is the unified-dashboard store: one row per external item, the
    mapped fields normalised, queryable by entity for widgets that pull
    Monday data alongside LMS and aviation data.
    """

    connector = models.ForeignKey(
        ExternalConnector, on_delete=models.CASCADE,
        related_name="synced_items")
    external_id = models.CharField(max_length=120)
    entity = models.CharField(max_length=80)
    fields = models.JSONField(default=dict)
    external_updated_at = models.DateTimeField(null=True, blank=True)
    synced_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["connector", "external_id", "entity"],
                name="uniq_synced_item"),
        ]

    def __str__(self):
        return f"{self.entity}:{self.external_id}"


class IncomingWebhook(models.Model):
    """
    A received webhook delivery, kept verbatim for replay.

    Success is a lie unless it is *idempotent*: the same Monday update
    arriving twice (their retry policy guarantees it will) must apply
    once. ``delivery_id`` is the dedupe key.
    """

    connector = models.ForeignKey(
        ExternalConnector, on_delete=models.CASCADE, related_name="webhooks")
    delivery_id = models.CharField(max_length=120, db_index=True)
    event_type = models.CharField(max_length=80)
    payload = models.JSONField(default=dict)
    processed_at = models.DateTimeField(null=True, blank=True)
    processing_error = models.TextField(blank=True)
    received_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["connector", "delivery_id"],
                                    name="uniq_webhook_delivery"),
        ]


class WebhookEventDefinition(models.Model):
    """
    The platform's *outbound* webhook catalog, with a version.

    The contract is "fields added, never removed": each event names its
    schema version, and a subscriber reads what it knows. Events are
    registered in code (``connectors/events.py``) and mirrored here so
    the admin can see what exists without reading source.
    """

    event_key = models.CharField(max_length=80, unique=True)
    schema_version = models.PositiveIntegerField(default=1)
    description = models.CharField(max_length=255)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.event_key} (v{self.schema_version})"


class WebhookSubscription(models.Model):
    """
    A registered outbound webhook endpoint for one catalogued event.

    The ``secret_key`` signs every delivery with HMAC-SHA256 so the
    receiver can verify we sent it. Storing it here (rather than in
    the secret store) is a deliberate, documented tradeoff matching how
    the outage-reporter and calendar integrations hold their keys — we
    keep the value only for signing, never display it.
    """

    event_key = models.CharField(max_length=80, db_index=True)
    url = models.URLField(max_length=500)
    secret_key = models.CharField(max_length=128, blank=True, default="")
    is_active = models.BooleanField(default=True)
    description = models.CharField(max_length=255, blank=True)
    #: When True the engine sends deliveries over real HTTP (httpx) instead
    #: of the deterministic local fake. Off by default so the shared test
    #: schema and any subscription not yet vetted never leaves the box.
    live_transport = models.BooleanField(
        default=False,
        help_text="Use the live HTTP transport for this subscriber (opt-in).",
    )
    #: Optional auth header sent with every delivery. ``Bearer <token>``,
    #: ``Basic <credentials>``, or any value prefixed with a header name
    #: (``X-API-Key: …``). Stored verbatim, never displayed.
    auth_header = models.CharField(
        max_length=500, blank=True, default="",
        help_text="Optional auth header line(s), e.g. 'Bearer tok' or 'X-API-Key: k'.",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["event_key", "url"],
                                    name="uniq_webhook_subscription"),
        ]

    def __str__(self):
        return f"{self.event_key} → {self.url}"

    def auth_headers(self) -> dict[str, str]:
        """The extra headers the live transport attaches (empty for local fake)."""
        if not self.auth_header:
            return {}
        headers: dict[str, str] = {}
        for line in self.auth_header.splitlines():
            line = line.strip()
            if not line or ":" not in line:
                continue
            name, _, value = line.partition(":")
            headers[name.strip()] = value.strip()
        return headers


class OutboundWebhookDelivery(models.Model):
    """
    One attempted delivery of one event to one subscription.

    The row is the source of truth — status, attempt count, backoff
    schedule, last error, and the exact signature we sent. A delivery
    that dead-letters is not deleted; it is parked for inspection and
    manual replay, which is the whole point of a DLQ.
    """

    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        DELIVERED = "delivered", "Delivered"
        FAILED = "failed", "Failed"
        DEAD_LETTER = "dead_letter", "Dead letter"

    subscription = models.ForeignKey(
        WebhookSubscription, on_delete=models.CASCADE,
        related_name="deliveries")
    event_key = models.CharField(max_length=80, db_index=True)
    event_id = models.CharField(max_length=128)
    payload = models.JSONField(default=dict)
    status = models.CharField(
        max_length=16, choices=Status.choices, default=Status.PENDING)
    attempt = models.PositiveIntegerField(default=0)
    max_attempts = models.PositiveIntegerField(default=5)
    next_attempt_at = models.DateTimeField(null=True, blank=True)
    last_attempt_at = models.DateTimeField(null=True, blank=True)
    last_status_code = models.IntegerField(null=True, blank=True)
    last_error = models.TextField(blank=True)
    request_signature = models.CharField(max_length=64, blank=True)
    delivered_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["subscription", "event_id"],
                                    name="uniq_outbound_delivery"),
        ]
        indexes = [
            models.Index(fields=["status", "next_attempt_at"],
                         name="idx_delivery_due"),
        ]

    def __str__(self):
        return f"{self.event_key} [{self.status}] attempt {self.attempt}"
