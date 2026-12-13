"""Plugin framework acceptance tests (ADR-004, gap-closure Phase 2.1).

A manifest declares each domain app. The registry reads it; the gate answers
404 for the routes of a disabled plugin; ``/api/plugins/`` reports state and
navigation so the frontend can hide links.
"""
import pytest
from django.core.checks import run_checks
from django.test import Client, override_settings

from core_platform.plugins import get_registry, reset_registry

pytestmark = pytest.mark.django_db

DOMAIN_APPS = {
    "academic",
    "accounts",
    "assessment",
    "aviation",
    "operations",
    "workflow_engine",
    "collaboration",
    "communications",
    "connectors",
    "lti",
    "ai",
    "standards",
}


def test_every_domain_app_has_a_manifest():
    assert DOMAIN_APPS <= set(get_registry().plugins)


def test_manifests_pass_system_checks():
    problems = [
        message
        for message in run_checks()
        if message.id.startswith("plugins.") and message.is_serious()
    ]
    assert problems == []


def test_core_plugins_are_marked_core():
    registry = get_registry()
    assert registry.plugins["academic"].core is True
    assert registry.plugins["accounts"].core is True
    assert registry.plugins["workflow_engine"].core is False


def test_route_is_reachable_while_plugin_is_enabled():
    response = Client().get("/api/workflows/templates/")
    assert response.status_code != 404


@override_settings(PLUGINS_DISABLED=["workflow_engine"])
def test_route_disappears_when_plugin_is_disabled():
    response = Client().get("/api/workflows/templates/")
    assert response.status_code == 404
    assert response.json()["code"] == "plugin_disabled"


@override_settings(PLUGINS_DISABLED=["operations"])
def test_prefix_gate_disables_a_mounted_plugin():
    response = Client().get("/api/operations/classrooms/")
    assert response.status_code == 404


@override_settings(PLUGINS_DISABLED=["operations"])
def test_nav_data_reports_the_disabled_plugin():
    plugins = {p["slug"]: p for p in Client().get("/api/plugins/").json()["plugins"]}
    assert plugins["operations"]["enabled"] is False
    assert {entry["path"] for entry in plugins["operations"]["nav"]} >= {
        "/scheduling",
        "/classrooms",
    }
    # The frontend hides a nav entry whose plugin is disabled; enabled plugins
    # still carry their nav.
    assert plugins["aviation"]["enabled"] is True
    assert plugins["aviation"]["nav"]


@override_settings(PLUGINS_DISABLED=["operations"])
def test_other_plugins_keep_their_routes():
    assert Client().get("/api/workflows/templates/").status_code != 404


@override_settings(PLUGINS_DISABLED=["academic"])
def test_core_plugin_cannot_be_disabled():
    registry = get_registry()
    assert registry.is_enabled("academic") is True
    assert registry.disabled_slugs == set()
    assert any(code == "W001" for code, _msg, _hint in registry.warnings)


def test_registry_reloads_when_the_setting_changes():
    assert get_registry().is_enabled("assessment") is True
    with override_settings(PLUGINS_DISABLED=["assessment"]):
        assert get_registry().is_enabled("assessment") is False
    reset_registry()
    assert get_registry().is_enabled("assessment") is True
