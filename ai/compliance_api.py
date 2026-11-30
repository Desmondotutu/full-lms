"""
Sprint 32 — the HTTP surface for the AI regulatory compliance check.

Deliberately thin, like :mod:`ai.flight_api`: every decision was made in
:mod:`ai.compliance_ops` (authorisation, authority validation, grounding,
redaction, storage) and :mod:`ai.drafts` (the review lifecycle). This module
translates a request into one service call and a refusal back into a status
code, and reuses the Sprint 18 refusal-body shape — ``code``, ``detail``,
``remediation`` — so one client helper reads every AI refusal.

Generation answers with the **draft** (201), never a published document:
the review desk (``/api/ai/drafts/<pk>/approve|publish/``) owns everything
that happens after the draft exists, and this module does not duplicate it.
"""

from __future__ import annotations

from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from . import compliance_ops
from .flight_api import _draft_response, _refused_response


class ComplianceCheckGenerateView(APIView):
    """
    POST /api/ai/compliance/generate/

    Body: ``{"student": <id or "me">, "authority": "easa"}`` (authority
    optional, default ``easa``). The regulatory engine computes the
    requirement verdicts from the record; the model drafts the summary.
    The result is a draft invisible to the pilot until a second staff
    member approves and publishes it on the review desk.
    """

    permission_classes = [IsAuthenticated]

    def post(self, request):
        try:
            draft = compliance_ops.generate_compliance_check(
                actor=request.user,
                student_id=request.data.get("student") or "me",
                authority=request.data.get("authority") or "easa",
            )
        except compliance_ops.ComplianceAIRefused as exc:
            return _refused_response(exc)
        return Response(_draft_response(draft), status=status.HTTP_201_CREATED)


class ComplianceDocumentListView(APIView):
    """
    GET /api/ai/compliance/?student=<id|me>

    Only *published*, current-version compliance checks, scoped to the
    named pilot. This is the only read path a student's browser uses for
    these documents; it filters on the draft's ``target``, so one pilot's
    list never contains another's.
    """

    permission_classes = [IsAuthenticated]

    def get(self, request):
        try:
            documents = compliance_ops.visible_documents(
                actor=request.user,
                student_id=request.query_params.get("student") or "me",
                kind=compliance_ops.COMPLIANCE_KIND,
            )
        except compliance_ops.ComplianceAIRefused as exc:
            return _refused_response(exc)
        return Response({"items": [self._serialize(d) for d in documents]})

    @staticmethod
    def _serialize(draft) -> dict:
        body = draft.body or {}
        return {
            "id": draft.pk,
            "kind": draft.kind,
            "title": draft.title,
            "authority": (draft.target or {}).get("authority", ""),
            "text": body.get("text", ""),
            "model_name": draft.model_name,
            "provider_name": draft.provider_name,
            "is_ai_generated": draft.is_ai_generated,
            "approved_by": (
                f"{draft.approved_by.first_name} {draft.approved_by.last_name}"
            ).strip() if draft.approved_by else "",
            "published_at": draft.published_at,
        }
