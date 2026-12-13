"""Plugin registry and route gate (ADR-004, gap-closure Phase 2.1).

A domain app declares itself with a ``manifest.yaml`` at its app root. The
registry reads every installed app's manifest, reports which plugins are on,
and the gate answers 404 for a disabled plugin's routes. Navigation is served
from the same data at ``/api/plugins/`` so the frontend can hide links.

Disabling is configuration only: set ``PLUGINS_DISABLED`` (comma-separated
slugs in the environment, or a list in settings). Core plugins cannot be
disabled; the registry keeps them on and ``manage.py check`` warns.
"""
from __future__ import annotations

import logging
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable

import yaml
from django.apps import apps
from django.conf import settings
from django.core.checks import Error, Warning, register
from django.http import HttpResponseNotFound, JsonResponse
from django.test.signals import setting_changed
from django.urls import Resolver404, resolve

logger = logging.getLogger(__name__)

MANIFEST_NAME = "manifest.yaml"
REQUIRED_KEYS = ("slug", "name", "version")
DISABLED_SETTING = "PLUGINS_DISABLED"


@dataclass(frozen=True)
class PluginNav:
    """One navigation link owned by a plugin."""

    key: str
    label: str
    path: str

    def as_dict(self) -> dict:
        return {"key": self.key, "label": self.label, "path": self.path}


@dataclass
class Plugin:
    """A domain app described by its manifest."""

    slug: str
    name: str
    version: str
    app_label: str
    path: str
    description: str = ""
    core: bool = False
    nav: tuple[PluginNav, ...] = field(default_factory=tuple)
    url_prefixes: tuple[str, ...] = field(default_factory=tuple)
    enabled: bool = True

    def as_dict(self) -> dict:
        return {
            "slug": self.slug,
            "name": self.name,
            "version": self.version,
            "description": self.description,
            "core": self.core,
            "enabled": self.enabled,
            "nav": [entry.as_dict() for entry in self.nav],
        }


class PluginRegistry:
    """Reads manifests once, then answers enable/disable questions."""

    def __init__(self):
        self.plugins: dict[str, Plugin] = {}
        self.errors: list[tuple[str, str, str]] = []
        self.warnings: list[tuple[str, str, str]] = []
        self._load()

    # -- loading -------------------------------------------------------
    def _load(self) -> None:
        disabled = {
            str(slug).strip()
            for slug in (getattr(settings, DISABLED_SETTING, None) or [])
            if str(slug).strip()
        }
        seen_manifests: dict[str, Path] = {}

        for config in apps.get_app_configs():
            manifest = Path(config.path) / MANIFEST_NAME
            if not manifest.is_file():
                continue

            data = self._read_manifest(manifest)
            if data is None:
                continue

            slug = str(data.get("slug") or config.label)
            if slug in seen_manifests:
                self.errors.append(
                    (
                        "E003",
                        f"Plugin manifest {manifest} repeats slug '{slug}' "
                        f"already defined by {seen_manifests[slug]}.",
                        "Give each plugin a unique slug.",
                    )
                )
                continue
            seen_manifests[slug] = manifest

            plugin = Plugin(
                slug=slug,
                name=str(data.get("name") or config.name),
                version=str(data.get("version") or ""),
                app_label=config.label,
                path=str(manifest.parent),
                description=str(data.get("description") or ""),
                core=bool(data.get("core", False)),
                nav=self._parse_nav(slug, data.get("nav")),
                url_prefixes=self._parse_prefixes(slug, data.get("url_prefixes")),
                enabled=True,
            )
            self._validate(slug, data, plugin, manifest)

            if slug in disabled:
                if plugin.core:
                    self.warnings.append(
                        (
                            "W001",
                            f"Core plugin '{slug}' is listed in {DISABLED_SETTING} "
                            "but cannot be disabled; it stays enabled.",
                            "Remove the core plugin from the disabled list.",
                        )
                    )
                else:
                    plugin.enabled = False

            self.plugins[slug] = plugin

    def _read_manifest(self, manifest: Path) -> dict | None:
        try:
            data = yaml.safe_load(manifest.read_text(encoding="utf-8"))
        except (OSError, yaml.YAMLError) as exc:
            self.errors.append(
                (
                    "E002",
                    f"Plugin manifest {manifest} cannot be read: {exc}",
                    "Fix the file so it parses as YAML.",
                )
            )
            return None
        if not isinstance(data, dict):
            self.errors.append(
                (
                    "E002",
                    f"Plugin manifest {manifest} must contain a YAML mapping.",
                    "Start the file with key: value pairs.",
                )
            )
            return None
        return data

    def _parse_nav(self, slug: str, raw) -> tuple[PluginNav, ...]:
        if raw in (None, ""):
            return ()
        if not isinstance(raw, list):
            self.errors.append(
                ("E005", f"Plugin '{slug}': nav must be a list.", "Use a YAML list of key/label/path entries.")
            )
            return ()
        entries = []
        for item in raw:
            if not isinstance(item, dict) or not all(item.get(k) for k in ("key", "label", "path")):
                self.errors.append(
                    ("E005", f"Plugin '{slug}': each nav entry needs key, label and path.", "Fix the nav entry.")
                )
                continue
            entries.append(PluginNav(key=str(item["key"]), label=str(item["label"]), path=str(item["path"])))
        return tuple(entries)

    def _parse_prefixes(self, slug: str, raw) -> tuple[str, ...]:
        if raw in (None, ""):
            return ()
        if not isinstance(raw, list) or not all(isinstance(p, str) for p in raw):
            self.errors.append(
                ("E006", f"Plugin '{slug}': url_prefixes must be a list of strings.", "Fix the url_prefixes entry.")
            )
            return ()
        # "/" would gate the whole site; refuse it.
        return tuple(p for p in raw if p.startswith("/") and p != "/")

    def _validate(self, slug: str, data: dict, plugin: Plugin, manifest: Path) -> None:
        missing = [key for key in REQUIRED_KEYS if not data.get(key)]
        if missing:
            self.errors.append(
                (
                    "E001",
                    f"Plugin manifest {manifest} is missing: {', '.join(missing)}.",
                    "Add the required key(s) to the manifest.",
                )
            )
        if not isinstance(data.get("core", False), bool):
            self.errors.append(
                ("E004", f"Plugin '{slug}': core must be true or false.", "Use a boolean value.")
            )

    # -- queries -------------------------------------------------------
    @property
    def enabled_slugs(self) -> set[str]:
        return {slug for slug, plugin in self.plugins.items() if plugin.enabled}

    @property
    def disabled_slugs(self) -> set[str]:
        return {slug for slug, plugin in self.plugins.items() if not plugin.enabled}

    def is_enabled(self, slug: str) -> bool:
        plugin = self.plugins.get(slug)
        return bool(plugin and plugin.enabled)

    def as_list(self) -> list[dict]:
        return [self.plugins[slug].as_dict() for slug in sorted(self.plugins)]

    def blocked_slug(self, path: str) -> str | None:
        """Return the disabled plugin that owns ``path``, if any."""
        disabled = self.disabled_slugs
        if not disabled:
            return None

        app_label = self._app_label_for_path(path)
        if app_label in disabled:
            return app_label

        for slug in disabled:
            for prefix in self.plugins[slug].url_prefixes:
                if path.startswith(prefix):
                    return slug
        return None

    @staticmethod
    def _app_label_for_path(path: str) -> str:
        try:
            match = resolve(path)
        except Exception:  # any resolver failure means "no owner"
            return ""
        view = match.func
        target = getattr(view, "cls", None) or view
        module = getattr(target, "__module__", "") or ""
        return module.split(".", 1)[0]


_registry: PluginRegistry | None = None
_lock = threading.Lock()


def get_registry() -> PluginRegistry:
    """Return the process-wide registry, loading it on first use."""
    global _registry
    if _registry is None:
        with _lock:
            if _registry is None:
                _registry = PluginRegistry()
    return _registry


def reset_registry() -> None:
    """Drop the cache so the next caller re-reads settings and manifests."""
    global _registry
    with _lock:
        _registry = None


def _on_setting_changed(setting: str, **kwargs) -> None:
    if setting in (DISABLED_SETTING, "INSTALLED_APPS"):
        reset_registry()


setting_changed.connect(_on_setting_changed, dispatch_uid="core_platform.plugins.reset")


class PluginGateMiddleware:
    """Answer 404 for routes owned by a disabled plugin."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        slug = get_registry().blocked_slug(request.path_info)
        if slug:
            detail = f"The '{slug}' plugin is disabled."
            if request.path_info.startswith("/api/"):
                return JsonResponse({"detail": detail, "code": "plugin_disabled"}, status=404)
            return HttpResponseNotFound(detail)
        return self.get_response(request)


def plugin_registry_view(request) -> JsonResponse:
    """List every plugin, its state and the navigation it owns."""
    return JsonResponse({"plugins": get_registry().as_list()})


@register()
def check_plugin_manifests(app_configs=None, **kwargs) -> Iterable:
    """Report manifest defects to ``manage.py check``."""
    registry = get_registry()
    messages = [Error(message, id=f"plugins.{code}", hint=hint) for code, message, hint in registry.errors]
    messages += [Warning(message, id=f"plugins.{code}", hint=hint) for code, message, hint in registry.warnings]
    return messages
