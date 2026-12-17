"""Plugin registry and route gate (ADR-004, gap-closure Phase 2.1/2.2).

A manifest is a YAML file that describes one plugin:

* ``<app>/manifest.yaml`` — the whole Django app is the plugin.
* ``<app>/manifests/<slug>.yaml`` — one feature of the app is the plugin.

A plugin owns routes in one of two ways:

* no ``views`` key — it owns every route whose view lives in its app;
* a ``views`` list of dotted modules — it owns only routes whose view is
  defined in one of those modules.

The registry reads every manifest at startup. A broken manifest raises
``ImproperlyConfigured``: the process does not start on a half-read registry,
and ``manage.py check`` shows the same text as one error.

``PLUGINS_DISABLED`` (comma-separated slugs in the environment, or a list in
settings) turns a plugin off. Its routes then answer 404 and ``/api/plugins/``
marks it as disabled so the frontend can hide its links. Core plugins cannot
be disabled; the registry keeps them on and ``manage.py check`` warns.
"""

from __future__ import annotations

import threading
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path

import yaml
from django.apps import apps
from django.conf import settings
from django.core.checks import Error, Warning, register
from django.core.exceptions import ImproperlyConfigured
from django.http import HttpResponseNotFound, JsonResponse
from django.test.signals import setting_changed
from django.urls import Resolver404, resolve

MANIFEST_NAME = "manifest.yaml"
ADDON_DIR = "manifests"
REQUIRED_KEYS = ("slug", "name", "version")
ALLOWED_KEYS = REQUIRED_KEYS + ("description", "core", "nav", "views")
DISABLED_SETTING = "PLUGINS_DISABLED"


class PluginManifestError(ImproperlyConfigured):
    """Raised when one or more manifests cannot be used."""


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
    """A plugin described by its manifest."""

    slug: str
    name: str
    version: str
    app_label: str
    path: str
    description: str = ""
    core: bool = False
    nav: tuple[PluginNav, ...] = field(default_factory=tuple)
    views: tuple[str, ...] = field(default_factory=tuple)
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

    def owns_module(self, module: str) -> bool:
        """True when ``module`` holds a view this plugin owns."""
        if self.views:
            return any(module == view or module.startswith(view + ".") for view in self.views)
        return module.split(".", 1)[0] == self.app_label


class PluginRegistry:
    """Reads every manifest once, then answers enable/disable questions."""

    def __init__(self):
        self.plugins: dict[str, Plugin] = {}
        self.errors: list[str] = []
        self.warnings: list[str] = []
        self._load()
        if self.errors:
            raise PluginManifestError(
                "Broken plugin manifest(s):\n" + "\n".join(f"  {line}" for line in self.errors)
            )

    # -- loading -------------------------------------------------------
    def _load(self) -> None:
        disabled = {
            str(slug).strip()
            for slug in (getattr(settings, DISABLED_SETTING, None) or [])
            if str(slug).strip()
        }

        for config in apps.get_app_configs():
            for manifest in _manifest_paths(config):
                self._add(config, manifest)

        for plugin in self.plugins.values():
            if plugin.slug not in disabled:
                continue
            if plugin.core:
                self.warnings.append(
                    f"W001 core plugin '{plugin.slug}' is listed in {DISABLED_SETTING} "
                    "but cannot be disabled; it stays enabled. Remove it from the list."
                )
            else:
                plugin.enabled = False

    def _add(self, config, manifest: Path) -> None:
        data = self._read(manifest)
        if data is None:
            return

        slug = str(data.get("slug") or config.label)
        if slug in self.plugins:
            self._error("E003", f"{manifest} repeats slug '{slug}'.")
            return

        missing = [key for key in REQUIRED_KEYS if not data.get(key)]
        if missing:
            self._error("E001", f"{manifest} is missing: {', '.join(missing)}.")
        unknown = sorted(set(data) - set(ALLOWED_KEYS))
        if unknown:
            self._error("E007", f"{manifest} has unknown key(s): {', '.join(unknown)}.")

        core = data.get("core", False)
        if not isinstance(core, bool):
            self._error("E004", f"{manifest}: core must be true or false.")
            core = False

        self.plugins[slug] = Plugin(
            slug=slug,
            name=str(data.get("name") or config.name),
            version=str(data.get("version") or ""),
            app_label=config.label,
            path=str(manifest.parent),
            description=str(data.get("description") or ""),
            core=core,
            nav=self._nav(manifest, data.get("nav")),
            views=self._views(manifest, config.label, data.get("views")),
        )

    def _read(self, manifest: Path) -> dict | None:
        try:
            data = yaml.safe_load(manifest.read_text(encoding="utf-8"))
        except (OSError, yaml.YAMLError) as exc:
            self._error("E002", f"{manifest} cannot be read: {exc}")
            return None
        if not isinstance(data, dict):
            self._error("E002", f"{manifest} must contain a YAML mapping.")
            return None
        return data

    def _nav(self, manifest: Path, raw) -> tuple[PluginNav, ...]:
        if raw in (None, ""):
            return ()
        if not isinstance(raw, list):
            self._error("E005", f"{manifest}: nav must be a list.")
            return ()
        entries = []
        for item in raw:
            if not isinstance(item, dict) or not all(
                item.get(key) for key in ("key", "label", "path")
            ):
                self._error("E005", f"{manifest}: each nav entry needs key, label and path.")
                continue
            entries.append(
                PluginNav(key=str(item["key"]), label=str(item["label"]), path=str(item["path"]))
            )
        return tuple(entries)

    def _views(self, manifest: Path, app_label: str, raw) -> tuple[str, ...]:
        if raw in (None, ""):
            return ()
        if not isinstance(raw, list) or not all(isinstance(item, str) and item for item in raw):
            self._error("E006", f"{manifest}: views must be a list of dotted module paths.")
            return ()
        for module in raw:
            if module.split(".", 1)[0] != app_label:
                self._error(
                    "E006",
                    f"{manifest}: view module '{module}' is not part of app '{app_label}'.",
                )
        return tuple(raw)

    def _error(self, code: str, message: str) -> None:
        self.errors.append(f"{code} {message}")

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
        if not self.disabled_slugs:
            return None
        module = _view_module(path)
        if not module:
            return None
        for slug in sorted(self.disabled_slugs):
            if self.plugins[slug].owns_module(module):
                return slug
        return None


def _manifest_paths(config) -> list[Path]:
    root = Path(config.path)
    paths = [root / MANIFEST_NAME] if (root / MANIFEST_NAME).is_file() else []
    addon_dir = root / ADDON_DIR
    if addon_dir.is_dir():
        paths.extend(sorted(addon_dir.glob("*.yaml")))
    return paths


def _view_module(path: str) -> str:
    """Dotted module that defines the view for ``path``; '' if it does not resolve."""
    try:
        match = resolve(path)
    except Resolver404:
        return ""
    view = getattr(match.func, "cls", None) or match.func
    return getattr(view, "__module__", "") or ""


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


def preflight() -> None:
    """Load the registry at boot so a broken manifest stops the server.

    Called from ``flexicash/wsgi.py`` and ``flexicash/asgi.py``. ``manage.py
    check`` does not import those, so it still reports the defect as one error
    instead of a traceback.
    """
    get_registry()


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
    try:
        registry = get_registry()
    except PluginManifestError as exc:
        return [Error(str(exc), id="plugins.E000")]
    return [Warning(message, id="plugins.W001") for message in registry.warnings]
