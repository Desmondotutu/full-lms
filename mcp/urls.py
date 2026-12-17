from django.urls import path

# Importing the tools registers them: discovery is the import. If this
# line is ever removed the endpoint still answers — with an empty
# tools/list, which is exactly the failure a static list would hide.
from . import tools as _tools  # noqa: F401
from .api import rpc_endpoint
from .approvals_api import ApprovalDecisionView, ApprovalQueueView

urlpatterns = [
    path("api/mcp/", rpc_endpoint, name="mcp-rpc"),
    path("api/mcp/approvals/", ApprovalQueueView.as_view(), name="mcp-approvals"),
    path(
        "api/mcp/approvals/<int:approval_id>/decide/",
        ApprovalDecisionView.as_view(),
        name="mcp-approval-decide",
    ),
]
