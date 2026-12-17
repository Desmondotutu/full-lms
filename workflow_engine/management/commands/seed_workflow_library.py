"""
Seed the first workflow-template library (T-WF-05).

Seeds a small, idempotent library of workflow templates and the absorbed
Monday.com automations as live rules (T-WF-04). Candidate pool from scope
§11.1 D3; the event vocabulary is the closed KNOWN_EVENTS set.

Idempotent: re-running does not duplicate templates or rules.
"""

from django.core.management.base import BaseCommand
from django.db import transaction

from workflow_engine.models import (
    WorkflowRule,
    WorkflowTemplate,
)
from workflow_engine.services import create_new_version

# (name, description, definition)
TEMPLATE_LIBRARY = [
    (
        "Enrolment approval",
        "Approve enrolments once the add deadline has passed.",
        {
            "events": ["session.completed"],
            "conditions": [{"field": "attendance", "op": ">=", "value": 90}],
            "actions": [{"type": "notify", "target": "head_of_training"}],
        },
    ),
    (
        "Licence expiry alert (30d)",
        "Warn the learner and HoT 30 days before a licence expires.",
        {
            "events": ["licence.expiry_30d"],
            "conditions": [{"field": "expiring", "op": "==", "value": True}],
            "actions": [
                {"type": "notify", "target": "head_of_training"},
                {"type": "notify", "target": "system"},
            ],
        },
    ),
    (
        "Pass/fail grading gate",
        "Notify QM when a grading gate passes (score ≥ 70 AND attendance ≥ 90%).",
        {
            "events": ["grading.pass_fail_gate"],
            "conditions": [
                {"field": "score", "op": ">=", "value": 70},
                {"field": "attendance", "op": ">=", "value": 90},
            ],
            "actions": [
                {"type": "notify", "target": "qm"},
                {
                    "type": "record_audit",
                    "action": "grading.gate_passed",
                    "target_type": "assessment",
                },
            ],
        },
    ),
    (
        "Certificate issuance",
        "Record certificate issuance on the audit trail.",
        {
            "events": ["certificate.issued"],
            "conditions": [],
            "actions": [
                {
                    "type": "record_audit",
                    "action": "certificate.issued_workflow",
                    "target_type": "certificate",
                },
            ],
        },
    ),
]

# Monday-absorbed automations (BR-01..07) as live rules.
MONDAY_RULES = [
    {
        "name": "BR-01 Licence expiry alerts (60/30/15d)",
        "events": ["licence.expiry_60d", "licence.expiry_30d", "licence.expiry_15d"],
        "conditions": [],
        "actions": [{"type": "notify", "target": "head_of_training"}],
    },
    {
        "name": "BR-02 Dispatch lock on expired licence",
        "events": ["dispatch.lock_on_expired_licence"],
        "conditions": [{"field": "licence_expired", "op": "==", "value": True}],
        "actions": [{"type": "record_audit", "action": "dispatch.locked"}],
    },
    {
        "name": "BR-03 AOG/high-priority SIM alerts",
        "events": ["sim.aog_alert", "sim.high_priority_alert"],
        "conditions": [],
        "actions": [{"type": "notify", "target": "institution_admin"}],
    },
    {
        "name": "BR-04 Auto evaluation link on session completion",
        "events": ["evaluation.link_auto_send"],
        "conditions": [],
        "actions": [{"type": "notify", "target": "system"}],
    },
    {
        "name": "BR-05 Pass/fail formula gate",
        "events": ["grading.pass_fail_gate"],
        "conditions": [
            {"field": "score", "op": ">=", "value": 70},
            {"field": "attendance", "op": ">=", "value": 90},
        ],
        "actions": [{"type": "notify", "target": "qm"}],
    },
    {
        "name": "BR-06 Audit non-conformance → CAPA auto-creation",
        "events": ["qms.nonconformance_auto_capa"],
        "conditions": [],
        "actions": [{"type": "record_audit", "action": "qms.capa_created"}],
    },
    {
        "name": "BR-07 Procurement escalation > $500 to Accountable Manager",
        "events": ["procurement.escalation_over_500"],
        "conditions": [{"field": "amount", "op": ">", "value": 500}],
        "actions": [{"type": "notify", "target": "institution_admin"}],
    },
]


class Command(BaseCommand):
    help = "Seed the first workflow-template library and Monday-absorbed rules."

    @transaction.atomic
    def handle(self, *args, **options):
        created_templates = 0
        created_rules = 0

        for name, description, definition in TEMPLATE_LIBRARY:
            template, was_created = WorkflowTemplate.objects.get_or_create(
                name=name,
                defaults={"description": description},
            )
            if was_created:
                create_new_version(template, definition=definition)
                created_templates += 1

        for spec in MONDAY_RULES:
            # A template per rule name, then a live rule from it.
            template, _ = WorkflowTemplate.objects.get_or_create(
                name=spec["name"],
                defaults={"description": "Monday.com-absorbed automation."},
            )
            version = template.current_version
            if version is None:
                version = create_new_version(
                    template,
                    definition={
                        "events": spec["events"],
                        "conditions": spec["conditions"],
                        "actions": spec["actions"],
                    },
                )
            rule, was_created = WorkflowRule.objects.get_or_create(
                name=spec["name"],
                defaults={"version": version, "enabled": True},
            )
            if was_created:
                created_rules += 1

        self.stdout.write(
            self.style.SUCCESS(
                f"Workflow library seeded: {created_templates} templates created, "
                f"{created_rules} rules created."
            )
        )
