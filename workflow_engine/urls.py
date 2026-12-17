"""
Workflow engine API URLs (T-WF-06) — mounted at ``/api/workflows/``.

The authoring screen under Admin Tools is the only consumer; every route is
role-gated in the views (`WorkflowAuthorView`).
"""

from __future__ import annotations

from django.urls import path

from .views import (
    WorkflowEventListView,
    WorkflowExecutionListView,
    WorkflowRuleDetailView,
    WorkflowRuleListView,
    WorkflowTemplateDetailView,
    WorkflowTemplateListView,
    WorkflowVersionListView,
)

urlpatterns = [
    path("events/", WorkflowEventListView.as_view(), name="workflow-events"),
    path("templates/", WorkflowTemplateListView.as_view(), name="workflow-templates"),
    path(
        "templates/<int:pk>/",
        WorkflowTemplateDetailView.as_view(),
        name="workflow-template",
    ),
    path(
        "templates/<int:pk>/versions/",
        WorkflowVersionListView.as_view(),
        name="workflow-versions",
    ),
    path("rules/", WorkflowRuleListView.as_view(), name="workflow-rules"),
    path("rules/<int:pk>/", WorkflowRuleDetailView.as_view(), name="workflow-rule"),
    path("executions/", WorkflowExecutionListView.as_view(), name="workflow-executions"),
]
