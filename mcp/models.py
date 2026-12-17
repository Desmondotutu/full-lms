"""
Phase 4 Sprint 21 — MCP server & AI agent exposure.
"""

from django.conf import settings
from django.db import models


class AgentActionApproval(models.Model):
    """
    The human-approval queue for agent-initiated mutations.

    An MCP tool with ``mutates=True`` never runs when called: the
    dispatcher parks the call here and returns the pending id. A human
    with the tool's permission approves or rejects through the admin
    API; the wrapped function runs only on approval, with the approval
    row id passed as ``approval_id`` so the effect and its permission
    are one auditable pair.

    The stored ``arguments`` are exactly what the agent sent. Storing
    the *validated* form would let a schema change silently rewrite
    what a human thought they were approving.
    """

    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        APPROVED = "approved", "Approved"
        REJECTED = "rejected", "Rejected"
        EXECUTED = "executed", "Executed"
        FAILED = "failed", "Failed"

    tool_name = models.CharField(max_length=100)
    arguments = models.JSONField(default=dict)
    requested_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="mcp_action_requests",
    )
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PENDING)
    result = models.JSONField(null=True, blank=True)
    error = models.TextField(blank=True)
    decided_by = models.ForeignKey(
        "accounts.CustomUser",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="mcp_action_decisions",
    )
    decided_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.tool_name} ({self.status})"
