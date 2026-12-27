"""System Settings API (D3/D5 admin page backend).

GET/POST /api/v1/system-settings/ backed by ``AdminSetting`` — the
routes ``frontend/src/api/systemSettings.ts`` calls. Covers defaults on
a fresh database, the update round-trip, router-role gating
(platform_admin / head_of_training), validation, and that the runtime
consumers (migration mode, virtual classroom, workflow authoring) read
what the page saves.
"""
import uuid

import pytest
from django.core.management import call_command
from rest_framework.test import APIClient

from accounts.models.custom_user import CustomUser
from core_platform.models import AdminSetting, set_setting
from core_platform.system_settings import DEFAULT_SYSTEM_SETTINGS

TEST_DOMAIN = "test.localhost"
URL = "/api/v1/system-settings/"
UPDATE_URL = "/api/v1/system-settings/update/"


def _user(prefix, role, **extra):
    suffix = uuid.uuid4().hex[:8]
    return CustomUser.objects.create_user(
        email=f"{prefix}_{suffix}@aviatolms.com",
        password="TestPass123!",
        first_name=prefix.title(),
        last_name="Tester",
        role=role,
        is_active=True,
        **extra,
    )


def _client(user=None):
    client = APIClient(SERVER_NAME=TEST_DOMAIN)
    if user is not None:
        client.force_authenticate(user)
    return client


@pytest.fixture
def platform_admin(db):
    return _user("sysadmin", "platform_admin")


@pytest.fixture
def head_of_training(db):
    return _user("hot", "head_of_training")


class TestGetDefaults:
    def test_fresh_database_returns_defaults_without_writing(
        self, platform_admin,
    ):
        resp = _client(platform_admin).get(URL)
        assert resp.status_code == 200, resp.content
        assert resp.data == DEFAULT_SYSTEM_SETTINGS
        # Exact shape the frontend type declares.
        assert resp.data["course_map_covered_rule"]["rule"] == (
            "content_completed_and_graded_submitted"
        )
        assert resp.data["workflow_authoring_roles"]["roles"] == [
            "platform_admin", "head_of_training", "quality_manager",
        ]
        assert resp.data["workflow_custom_events_allowed"]["allowed"] is False
        assert resp.data["virtual_classroom_enabled"]["enabled"] is False
        assert resp.data["migration_mode"]["mode"] == "start_fresh"
        assert resp.data["blackboard_parity_features"]["features"] == []
        for setting in resp.data.values():
            assert isinstance(setting["description"], str)
            assert setting["description"]
        # A GET must not seed rows.
        assert AdminSetting.objects.count() == 0

    def test_head_of_training_can_read(self, head_of_training):
        resp = _client(head_of_training).get(URL)
        assert resp.status_code == 200, resp.content

    def test_deprecated_api_alias_also_serves(self, platform_admin):
        resp = _client(platform_admin).get("/api/system-settings/")
        assert resp.status_code == 200, resp.content

    def test_malformed_stored_rows_fall_back_to_defaults(self, platform_admin):
        set_setting("course_map_covered_rule", {"rule": "nonsense"})
        set_setting("workflow_custom_events_allowed", {"allowed": "yes"})
        set_setting("migration_mode", "not-a-dict")
        resp = _client(platform_admin).get(URL)
        assert resp.status_code == 200, resp.content
        assert resp.data["course_map_covered_rule"] == (
            DEFAULT_SYSTEM_SETTINGS["course_map_covered_rule"]
        )
        assert resp.data["workflow_custom_events_allowed"]["allowed"] is False
        assert resp.data["migration_mode"]["mode"] == "start_fresh"

    def test_legacy_qm_role_is_presented_as_quality_manager(
        self, platform_admin,
    ):
        # Rows seeded before the TOE roles existed carry the legacy
        # "qm" string; the page's checkbox value is quality_manager.
        set_setting("workflow_authoring_roles", {
            "roles": ["platform_admin", "head_of_training", "qm"],
            "description": "legacy",
        })
        resp = _client(platform_admin).get(URL)
        assert resp.data["workflow_authoring_roles"]["roles"] == [
            "platform_admin", "head_of_training", "quality_manager",
        ]


class TestUpdate:
    def test_full_frontend_payload_round_trips(self, platform_admin):
        payload = {"settings": {
            "course_map_covered_rule": {
                "rule": "content_completed_and_graded_passed",
                "description": "Option C",
            },
            "workflow_authoring_roles": {
                "roles": ["platform_admin", "quality_manager"],
                "description": "Admins and QM",
            },
            "workflow_custom_events_allowed": {
                "allowed": True, "description": "Custom events on",
            },
            "virtual_classroom_enabled": {
                "enabled": True, "description": "VC on",
            },
            "migration_mode": {
                "mode": "import_historical", "description": "Import",
            },
            "blackboard_parity_features": {
                "features": ["course_copy", "smart_notifications"],
                "description": "Two features",
            },
        }}
        resp = _client(platform_admin).post(UPDATE_URL, payload, format="json")
        assert resp.status_code == 200, resp.content
        assert resp.data == payload["settings"]

        resp = _client(platform_admin).get(URL)
        assert resp.status_code == 200
        assert resp.data == payload["settings"]

        rows = {row.key: row for row in AdminSetting.objects.all()}
        assert set(rows) == set(payload["settings"])
        assert rows["migration_mode"].value["mode"] == "import_historical"
        assert rows["migration_mode"].updated_by == platform_admin

    def test_partial_update_merges_and_keeps_other_settings(
        self, head_of_training,
    ):
        client = _client(head_of_training)
        resp = client.post(UPDATE_URL, {"settings": {
            "virtual_classroom_enabled": {"enabled": True},
        }}, format="json")
        assert resp.status_code == 200, resp.content
        assert resp.data["virtual_classroom_enabled"] == {
            "enabled": True,
            "description": (
                DEFAULT_SYSTEM_SETTINGS["virtual_classroom_enabled"]
                ["description"]
            ),
        }
        assert resp.data["course_map_covered_rule"] == (
            DEFAULT_SYSTEM_SETTINGS["course_map_covered_rule"]
        )
        assert AdminSetting.objects.count() == 1

    def test_saved_values_reach_runtime_consumers(self, platform_admin):
        resp = _client(platform_admin).post(UPDATE_URL, {"settings": {
            "migration_mode": {"mode": "import_historical"},
            "virtual_classroom_enabled": {"enabled": True},
            "workflow_authoring_roles": {"roles": ["quality_manager"]},
            "workflow_custom_events_allowed": {"allowed": True},
        }}, format="json")
        assert resp.status_code == 200, resp.content

        from connectors.etl import get_migration_mode
        from operations.classroom_models import can_use_virtual_classroom
        from workflow_engine.services import _can_author_workflow

        assert get_migration_mode() == "import_historical"
        assert can_use_virtual_classroom() is True
        qm = _user("qm", "quality_manager")
        student = _user("learner", "student")
        assert _can_author_workflow(qm) is True
        assert _can_author_workflow(student) is False

    def test_qm_alias_is_normalised_on_write(self, platform_admin):
        resp = _client(platform_admin).post(UPDATE_URL, {"settings": {
            "workflow_authoring_roles": {"roles": ["qm", "qm"]},
        }}, format="json")
        assert resp.status_code == 200, resp.content
        assert resp.data["workflow_authoring_roles"]["roles"] == [
            "quality_manager",
        ]
        row = AdminSetting.objects.get(key="workflow_authoring_roles")
        assert row.value["roles"] == ["quality_manager"]


class TestPermissions:
    @pytest.mark.parametrize("role", [
        "student", "instructor", "institution_admin", "quality_manager",
    ])
    def test_non_router_roles_are_forbidden(self, db, role):
        client = _client(_user("denied", role))
        assert client.get(URL).status_code == 403
        resp = client.post(UPDATE_URL, {"settings": {
            "migration_mode": {"mode": "import_historical"},
        }}, format="json")
        assert resp.status_code == 403
        assert AdminSetting.objects.count() == 0

    def test_unauthenticated_is_rejected(self, db):
        client = _client()
        assert client.get(URL).status_code in (401, 403)
        resp = client.post(UPDATE_URL, {"settings": {
            "migration_mode": {"mode": "import_historical"},
        }}, format="json")
        assert resp.status_code in (401, 403)


class TestValidation:
    @pytest.mark.parametrize("settings,error_key", [
        ({"course_map_covered_rule": {"rule": "everything"}},
         "course_map_covered_rule"),
        ({"migration_mode": {"mode": "merge"}}, "migration_mode"),
        ({"workflow_custom_events_allowed": {"allowed": "true"}},
         "workflow_custom_events_allowed"),
        ({"virtual_classroom_enabled": {"enabled": 1}},
         "virtual_classroom_enabled"),
        ({"workflow_authoring_roles": {"roles": ["superuser"]}},
         "workflow_authoring_roles"),
        ({"workflow_authoring_roles": {"roles": "platform_admin"}},
         "workflow_authoring_roles"),
        ({"blackboard_parity_features": {"features": ["teleport"]}},
         "blackboard_parity_features"),
        ({"blackboard_parity_features": {"features": "course_copy"}},
         "blackboard_parity_features"),
        ({"unknown_setting": {"enabled": True}}, "unknown_setting"),
        ({"migration_mode": {"mode": "start_fresh", "extra": 1}},
         "migration_mode"),
        ({"migration_mode": "start_fresh"}, "migration_mode"),
        ({"migration_mode": {"description": 42}}, "migration_mode"),
        ({"migration_mode": {"description": "x" * 501}}, "migration_mode"),
    ])
    def test_invalid_payloads_rejected(
        self, platform_admin, settings, error_key,
    ):
        resp = _client(platform_admin).post(
            UPDATE_URL, {"settings": settings}, format="json",
        )
        assert resp.status_code == 400, resp.content
        # The frontend displays errors.<key> verbatim as a string.
        assert isinstance(resp.data["errors"][error_key], str)
        assert AdminSetting.objects.count() == 0

    @pytest.mark.parametrize("payload", [
        {},
        {"settings": {}},
        {"settings": None},
        {"settings": {"migration_mode": {"mode": "start_fresh"}},
         "surprise": True},
    ])
    def test_malformed_envelope_rejected(self, platform_admin, payload):
        resp = _client(platform_admin).post(UPDATE_URL, payload, format="json")
        assert resp.status_code == 400, resp.content
        assert "settings" in resp.data["errors"]
        assert AdminSetting.objects.count() == 0

    def test_update_is_all_or_nothing(self, platform_admin):
        resp = _client(platform_admin).post(UPDATE_URL, {"settings": {
            "migration_mode": {"mode": "import_historical"},
            "course_map_covered_rule": {"rule": "bogus"},
        }}, format="json")
        assert resp.status_code == 400
        assert "course_map_covered_rule" in resp.data["errors"]
        assert AdminSetting.objects.count() == 0


class TestSeedCommand:
    def test_seeds_all_defaults_once(self, db):
        call_command("set_default_admin_settings")
        rows = {row.key: row.value for row in AdminSetting.objects.all()}
        assert rows == DEFAULT_SYSTEM_SETTINGS
        # The legacy "qm" string must not come back.
        assert "qm" not in rows["workflow_authoring_roles"]["roles"]

        set_setting("migration_mode", {"mode": "import_historical"})
        call_command("set_default_admin_settings")
        row = AdminSetting.objects.get(key="migration_mode")
        assert row.value == {"mode": "import_historical"}
