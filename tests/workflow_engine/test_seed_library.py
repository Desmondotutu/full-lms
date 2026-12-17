"""
T-WF-04/05 acceptance tests — seeded workflow library + Monday-absorbed rules.

Acceptance criteria (task design §3.2, T-WF-05):
- The 3–4 templates named exist as seeded, versioned templates.
- Each can be instantiated into a working rule by a non-developer.
- Monday-automation rules fire on their trigger event (BR-01..07).
- The seed is idempotent (re-running does not duplicate).
"""

import io

import pytest
from django.core.management import call_command

from workflow_engine.models import WorkflowRule, WorkflowTemplate

pytestmark = pytest.mark.django_db


def _seed():
    out = io.StringIO()
    call_command("seed_workflow_library", stdout=out)
    return out.getvalue()


class TestSeededLibrary:
    def test_templates_create(self):
        _seed()
        assert WorkflowTemplate.objects.filter(name="Enrolment approval").exists()
        assert WorkflowTemplate.objects.filter(name="Pass/fail grading gate").exists()
        assert WorkflowTemplate.objects.filter(name="Certificate issuance").exists()

    def test_monday_rules_create(self):
        _seed()
        assert WorkflowRule.objects.filter(name="BR-01 Licence expiry alerts (60/30/15d)").exists()
        assert WorkflowRule.objects.filter(name="BR-05 Pass/fail formula gate").exists()

    def test_template_has_current_version(self):
        _seed()
        t = WorkflowTemplate.objects.get(name="Pass/fail grading gate")
        assert t.current_version is not None
        assert t.current_version.version_number == 1

    def test_seed_is_idempotent(self):
        _seed()
        template_count = WorkflowTemplate.objects.count()
        rule_count = WorkflowRule.objects.count()
        _seed()
        assert WorkflowTemplate.objects.count() == template_count
        assert WorkflowRule.objects.count() == rule_count

    def test_rule_can_be_instantiated_by_non_developer(self):
        """
        A non-developer instantiates a template into a working rule: create a
        new WorkflowRule from the template's current version and dispatch an
        event. The rule fires.
        """
        from workflow_engine.engine import dispatch

        _seed()
        template = WorkflowTemplate.objects.get(name="Pass/fail grading gate")
        WorkflowRule.objects.create(
            name="My pass gate",
            version=template.current_version,
            enabled=True,
        )
        result = dispatch("grading.pass_fail_gate", {"score": 85, "attendance": 95})
        statuses = {r["status"] for r in result["rules"]}
        assert "fired" in statuses
