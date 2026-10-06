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
