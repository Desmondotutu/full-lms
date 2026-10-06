"""
Phase 4 Sprint 21 — MCP server & AI agent exposure.

The Model Context Protocol server. AI agents operate on platform data
through a JSON-RPC endpoint; every tool is permission-scoped, every call
is rate-limited and audited, and agent-initiated *mutations* stop at a
human approval queue.
"""

from django.apps import AppConfig


class MCPConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "mcp"
    verbose_name = "MCP server (Phase 4 Sprint 21)"
