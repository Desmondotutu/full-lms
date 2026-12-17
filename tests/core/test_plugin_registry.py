"""Plugin framework acceptance tests (ADR-004, gap-closure Phase 2.1/2.2).

A manifest declares each domain app or add-on. The registry reads it; the gate
answers 404 for the routes of a disabled plugin; ``/api/plugins/`` reports
state and navigation so the frontend can hide links.
"""

from types import SimpleNamespace

import pytest
from django.core.checks import run_checks
from django.test import Client, override_settings

from core_platform.plugins import (
    PluginManifestError,
    PluginRegistry,
    get_registry,
    preflight,
    reset_registry,
)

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

# slug, one route it owns
ADD_ONS = {
    "accessibility": "/api/content/accessibility-check/",
    "analytics": "/api/offerings/1/analytics/",
    "guidance": "/api/guidance/",
    "originality": "/api/originality/",
}


def test_every_domain_app_has_a_manifest():
    assert set(get_registry().plugins) >= DOMAIN_APPS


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
def test_whole_app_plugin_is_gated_by_its_app():
    assert Client().get("/api/operations/classrooms/").status_code == 404


@override_settings(PLUGINS_DISABLED=["operations"])
def test_nav_data_reports_the_disabled_plugin():
    plugins = {p["slug"]: p for p in Client().get("/api/plugins/").json()["plugins"]}
    assert plugins["operations"]["enabled"] is False
    assert {entry["path"] for entry in plugins["operations"]["nav"]} >= {
        "/scheduling",
        "/classrooms",
    }
    assert plugins["aviation"]["enabled"] is True
    assert plugins["aviation"]["nav"]


@override_settings(PLUGINS_DISABLED=["operations"])
def test_other_plugins_keep_their_routes():
    assert Client().get("/api/workflows/templates/").status_code != 404


@pytest.mark.parametrize("slug", sorted(ADD_ONS))
def test_add_on_routes_disappear_without_touching_the_core(slug):
    path = ADD_ONS[slug]
    assert Client().get(path).status_code != 404

    with override_settings(PLUGINS_DISABLED=[slug]):
        response = Client().get(path)
        assert response.status_code == 404
        assert response.json()["code"] == "plugin_disabled"
        # The add-on lives in a core app; the rest of that app still answers.
        assert Client().get("/api/courses/").status_code != 404


@override_settings(PLUGINS_DISABLED=["academic"])
def test_core_plugin_cannot_be_disabled():
    registry = get_registry()
    assert registry.is_enabled("academic") is True
    assert registry.disabled_slugs == set()
    assert any(message.startswith("W001") for message in registry.warnings)


def test_registry_reloads_when_the_setting_changes():
    assert get_registry().is_enabled("assessment") is True
    with override_settings(PLUGINS_DISABLED=["assessment"]):
        assert get_registry().is_enabled("assessment") is False
    reset_registry()
    assert get_registry().is_enabled("assessment") is True


# -- a broken manifest stops the registry and says why -----------------


@pytest.fixture
def manifest_app(tmp_path):
    """One fake app whose manifest the test writes."""
    manifest = tmp_path / "manifest.yaml"

    def app_config():
        return [SimpleNamespace(path=str(tmp_path), label="demo", name="Demo")]

    return manifest, app_config


def test_a_manifest_that_misses_a_key_fails_loudly(manifest_app, monkeypatch):
    manifest, app_config = manifest_app
    manifest.write_text("slug: demo\nname: Demo\n", encoding="utf-8")
    monkeypatch.setattr("core_platform.plugins.apps.get_app_configs", app_config)

    with pytest.raises(PluginManifestError, match="missing: version"):
        PluginRegistry()


def test_a_manifest_with_an_unknown_key_fails_loudly(manifest_app, monkeypatch):
    manifest, app_config = manifest_app
    manifest.write_text(
        "slug: demo\nname: Demo\nversion: 1.0.0\nview: demo.views\n", encoding="utf-8"
    )
    monkeypatch.setattr("core_platform.plugins.apps.get_app_configs", app_config)

    with pytest.raises(PluginManifestError, match="unknown key"):
        PluginRegistry()


def test_a_manifest_that_is_not_yaml_fails_loudly(manifest_app, monkeypatch):
    manifest, app_config = manifest_app
    manifest.write_text("slug: [demo\n", encoding="utf-8")
    monkeypatch.setattr("core_platform.plugins.apps.get_app_configs", app_config)

    with pytest.raises(PluginManifestError, match="cannot be read"):
        PluginRegistry()


def test_preflight_stops_startup_on_a_broken_manifest(manifest_app, monkeypatch):
    manifest, app_config = manifest_app
    manifest.write_text("slug: demo\nname: Demo\n", encoding="utf-8")
    monkeypatch.setattr("core_platform.plugins.apps.get_app_configs", app_config)
    reset_registry()
    try:
        with pytest.raises(PluginManifestError, match="missing: version"):
            preflight()
    finally:
        reset_registry()


def test_an_add_on_manifest_must_name_a_module_of_its_own_app(manifest_app, monkeypatch):
    manifest, app_config = manifest_app
    addon_dir = manifest.parent / "manifests"
    addon_dir.mkdir()
    (addon_dir / "extra.yaml").write_text(
        "slug: extra\nname: Extra\nversion: 1.0.0\nviews: [other.api.views]\n",
        encoding="utf-8",
    )
    monkeypatch.setattr("core_platform.plugins.apps.get_app_configs", app_config)

    with pytest.raises(PluginManifestError, match="not part of app 'demo'"):
        PluginRegistry()
