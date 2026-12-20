"""
The MCP tool registry.

A **tool** is a function over platform data that an AI agent may call,
wrapped in the three guardrails the sprint demands:

1. **Permission-scoped.** Each tool names a :class:`core_platform.rbac.
   Permission`; the dispatcher refuses the call before the function runs.
   An agent sees only what its credentials allow — there is no tool that
   bypasses the RBAC layer, because a tool *is* an RBAC check plus a
   function.

2. **Rate-limited and audited.** The dispatcher rate-limits per agent
   identity through ``core_platform.api.check_rate_limit`` and writes one
   ``AuditEvent`` per call — arguments included, because an agent reading
   a student record is exactly the access FERPA wants on the record.

3. **Human approval for mutations.** A tool that mutates declares
   ``mutates=True``. Calling it does not run the function: it creates an
   :class:`AgentActionApproval` row and returns the pending id. A human
   approves through the admin API, and only then does the function run.
   There is no flag that turns this off — the plan says "human approval
   for agent-initiated mutations", not "configurable approval".

Discovery is the registry itself: ``describe_tools()`` returns what
``tools/list`` serves, so a new tool registered in code is discoverable
by clients with no additional step (sprint task 2).
"""

from dataclasses import dataclass, field
from typing import Any, Callable, Optional


@dataclass(frozen=True)
class ToolParam:
    """One argument a tool accepts, described for the client."""

    name: str
    type: str                    # "string" | "integer" | "boolean"
    description: str
    required: bool = True


@dataclass(frozen=True)
class Tool:
    """A permission-scoped, audited, possibly-approval-gated capability."""

    name: str
    description: str
    permission: str              # core_platform.rbac.Permission *value*
    handler: Callable[..., Any]
    params: tuple = field(default_factory=tuple)
    mutates: bool = False        # True → human approval required
    read_only_safe: bool = True  # False → the call itself is noteworthy

    def describe(self) -> dict:
        """The ``tools/list`` entry, in MCP tool-description shape."""
        return {
            "name": self.name,
            "description": self.description,
            "inputSchema": {
                "type": "object",
                "properties": {
                    p.name: {"type": p.type, "description": p.description}
                    for p in self.params
                },
                "required": [p.name for p in self.params if p.required],
            },
        }


_REGISTRY: dict[str, Tool] = {}


def register(tool: Tool) -> Tool:
    """Register a tool. Duplicate names are a programming error."""
    if tool.name in _REGISTRY:
        raise ValueError(f"MCP tool '{tool.name}' is already registered.")
    _REGISTRY[tool.name] = tool
    return tool


def get_tool(name: str) -> Optional[Tool]:
    return _REGISTRY.get(name)


def describe_tools() -> list[dict]:
    """Everything a client may discover, sorted for a stable listing."""
    return [t.describe() for _, t in sorted(_REGISTRY.items())]


def tool_count() -> int:
    return len(_REGISTRY)


def _require_params(tool: Tool, arguments: dict) -> dict:
    """Coerce and check the declared arguments; refuse smuggled ones."""
    out = {}
    for p in tool.params:
        if p.name in arguments:
            out[p.name] = arguments[p.name]
        elif p.required:
            raise ValueError(f"Missing required argument '{p.name}'.")
    unknown = set(arguments) - {p.name for p in tool.params}
    if unknown:
        raise ValueError(
            f"Unknown argument(s) {sorted(unknown)}; "
            f"this tool accepts {sorted(p.name for p in tool.params)}.")
    return out
