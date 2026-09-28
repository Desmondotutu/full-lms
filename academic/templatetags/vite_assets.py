"""
Template tags to load Vite-built React assets from the manifest.

Usage in Django templates:
    {% load vite_assets %}
    {% vite_css %}
    {% vite_js %}

In development (VITE_DEV=True), points to the Vite dev server at localhost:3000.
In production, reads the built manifest from staticfiles/react/.
"""
import json
import os
from django import template
from django.conf import settings
from django.utils.safestring import mark_safe

register = template.Library()

MANIFEST_PATH = os.path.join(settings.BASE_DIR, "staticfiles", "react", ".vite", "manifest.json")


def _read_manifest():
    if not os.path.exists(MANIFEST_PATH):
        return {}
    with open(MANIFEST_PATH, "r") as f:
        return json.load(f)


def _is_dev():
    return getattr(settings, "VITE_DEV", False)


@register.simple_tag
def vite_css():
    if _is_dev():
        return mark_safe("")
    manifest = _read_manifest()
    main = manifest.get("src/main.tsx", {})
    css_files = main.get("css", [])
    if not css_files:
        return mark_safe("")
    tags = []
    for css in css_files:
        tags.append(
            f'<link rel="stylesheet" href="{settings.STATIC_URL}react/{css}">'
        )
    return mark_safe("\n".join(tags))


@register.simple_tag
def vite_js():
    if _is_dev():
        return mark_safe("""
            <script type="module" src="http://localhost:3000/@vite/client"></script>
            <script type="module" src="http://localhost:3000/src/main.tsx"></script>
        """)
    manifest = _read_manifest()
    main = manifest.get("src/main.tsx", {})
    js_file = main.get("file", "")
    if not js_file:
        return mark_safe("")
    return mark_safe(
        f'<script type="module" src="{settings.STATIC_URL}react/{js_file}"></script>'
    )
