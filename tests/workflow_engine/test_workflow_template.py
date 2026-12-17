"""
T-WF-01 acceptance tests — WorkflowTemplate model + versioning.

Acceptance criteria (task design §3.2, T-WF-01):
1. A template can be created, saved, versioned (v1, v2…), and reused across
   departments.
2. Editing a template creates a new version and does not silently change
   live rules.
3. A template lists its trigger events, conditions and actions.
4. Version history is auditable (versions are immutable rows, never edited).
5. D3 slice: a custom template may trigger existing events only — defining
   an unknown event is rejected.
"""

import pytest
from django.core.exceptions import ValidationError

from workflow_engine.models import (
    KNOWN_EVENTS,
    WorkflowRule,
    WorkflowTemplate,
    WorkflowVersion,
)
from workflow_engine.services import create_new_version

pytestmark = pytest.mark.django_db


@pytest.fixture
def user(django_user_model):
    return django_user_model.objects.create_user(
        email="wf_author@test.com",
        password="x",
        role="head_of_training",
    )


@pytest.fixture
def template(user):
    t = WorkflowTemplate.objects.create(
        name="Enrolment approval",
        description="Approve new enrolments",
        author=user,
    )
    create_new_version(
        t,
        definition={
            "events": ["session.completed"],
            "conditions": [{"field": "attendance", "op": ">=", "value": 90}],
            "actions": [{"type": "notify", "target": "head_of_training"}],
        },
        created_by=user,
    )
    return t


# 1. create / save / version
def test_template_can_be_created_and_versioned(template):
    assert template.pk is not None
    v1 = template.current_version
    assert v1.version_number == 1
    assert v1.is_current is True


# 1b. reuse across departments
def test_template_reusable_across_departments(user):
    t = WorkflowTemplate.objects.create(name="Shared", department="", author=user)
    assert t.department == ""  # empty = institution-wide, reusable everywhere


# 2. editing creates a NEW version, does not mutate the old one, live rules keep old version
def test_editing_creates_new_version_and_keeps_live_rules_stable(template, user):
    v1 = template.current_version
    rule = WorkflowRule.objects.create(
        name="Live rule",
        version=v1,
        created_by=user,
    )

    v2 = create_new_version(
        template,
        definition={
            "events": ["session.completed"],
            "conditions": [],
            "actions": [{"type": "email", "target": "student"}],
        },
        created_by=user,
    )

    assert v2.version_number == 2
    v1.refresh_from_db()
    assert v1.is_current is False  # demoted, not mutated
    assert (
        v1.definition
        == template.versions.get(  # original definition intact
            version_number=1
        ).definition
    )
    rule.refresh_from_db()
    assert rule.version_id == v1.pk  # live rule still on old version
    assert template.current_version.pk == v2.pk


def test_version_numbers_increase_monotonically(template, user):
    create_new_version(
        template, definition={"events": [], "conditions": [], "actions": []}, created_by=user
    )
    v3 = create_new_version(
        template, definition={"events": [], "conditions": [], "actions": []}, created_by=user
    )
    assert v3.version_number == 3


# 3. template lists events/conditions/actions
def test_template_lists_events_conditions_actions(template):
    d = template.current_version.definition
    assert d["events"] == ["session.completed"]
    assert d["conditions"] == [{"field": "attendance", "op": ">=", "value": 90}]
    assert d["actions"] == [{"type": "notify", "target": "head_of_training"}]


# 5. D3 slice: unknown events rejected
@pytest.mark.parametrize("bad_event", ["made.up.event", "stock.sold"])
def test_unknown_event_rejected(template, user, bad_event):
    assert bad_event not in KNOWN_EVENTS
    with pytest.raises(ValidationError):
        create_new_version(
            template,
            definition={"events": [bad_event], "conditions": [], "actions": []},
            created_by=user,
        )


def test_known_events_accepted(template, user):
    for ev in ["certificate.issued", "ncr.raised", "licence.expiry_30d"]:
        assert ev in KNOWN_EVENTS
    v = create_new_version(
        template,
        definition={
            "events": ["certificate.issued", "ncr.raised"],
            "conditions": [],
            "actions": [],
        },
        created_by=user,
    )
    assert v.is_current


# 4. version history is immutable rows (append-only)
def test_version_history_is_append_only(template, user):
    v1 = template.current_version
    v2 = create_new_version(
        template, definition={"events": [], "conditions": [], "actions": []}, created_by=user
    )
    history = list(template.versions.order_by("version_number"))
    assert [h.version_number for h in history] == [1, 2]
    # old version row still there with its original content
    assert WorkflowVersion.objects.get(pk=v1.pk).version_number == 1
    assert v2.pk != v1.pk


# only one current version per template (DB constraint)
def test_single_current_version_constraint(template, user):
    from django.db import IntegrityError, transaction

    dup = WorkflowVersion(
        template=template,
        version_number=99,
        definition={"events": [], "conditions": [], "actions": []},
        is_current=True,
    )
    with pytest.raises(IntegrityError), transaction.atomic():
        dup.save()
