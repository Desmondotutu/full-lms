"""
Sprint 30 — the HTTP surface for AI flight briefings and debriefs.

Deliberately thin, like :mod:`ai.ops_api`: every decision was made in
:mod:`ai.flight_ops` (authorisation, grounding, redaction, storage) and
:mod:`ai.drafts` (the review lifecycle). This module translates a request
into one service call and a refusal back into a status code, and reuses the
Sprint 18 refusal-body shape — ``code``, ``detail``, ``remediation`` — so one
client helper reads every AI refusal.

Generation answers with the **draft** (201), never a published document:
the review desk (``/api/ai/drafts/<pk>/approve|publish/``) owns everything
that happens after the draft exists, and this module does not duplicate it.
"""

from __future__ import annotations

from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from . import flight_ops


def _refused_response(exc: flight_ops.FlightAIRefused) -> Response:
    http_status = exc.status or status.HTTP_409_CONFLICT
    return Response(
        {"code": exc.code, "detail": exc.detail,
         "remediation": exc.remediation or {}},
        status=http_status,
    )


def _draft_response(draft) -> dict:
    body = draft.body or {}
    return {
        "draft_id": draft.pk,
        "kind": draft.kind,
        "status": draft.status,
        "title": draft.title,
        "text": body.get("text", ""),
        "model_name": draft.model_name,
        "provider_name": draft.provider_name,
        "degraded": bool(body.get("degraded")),
        "redactions": body.get("redactions", 0),
        "is_ai_generated": draft.is_ai_generated,
        "target": draft.target,
    }


class FlightBriefingGenerateView(APIView):
    """
    POST /api/ai/flight/briefings/generate/

    Body: ``{"student": <id or "me">}``. The pilot's own record grounds the
    briefing; the result is a draft invisible to the pilot until a second
    staff member approves and publishes it on the review desk.
    """

    permission_classes = [IsAuthenticated]

    def post(self, request):
        try:
            draft = flight_ops.generate_briefing(
                actor=request.user,
                student_id=request.data.get("student") or "me",
            )
        except flight_ops.FlightAIRefused as exc:
            return _refused_response(exc)
        return Response(_draft_response(draft), status=status.HTTP_201_CREATED)


class FlightDebriefGenerateView(APIView):
    """
    POST /api/ai/flight/debriefs/generate/

    Body: ``{"student": <id or "me">, "flight_log": <entry id>}``. The entry
    must belong to the named pilot — a debrief is grounded in one session.
    """

    permission_classes = [IsAuthenticated]

    def post(self, request):
        flight_log = request.data.get("flight_log")
        if not flight_log:
            return Response(
                {"code": "no_flight_log",
                 "detail": "Name the flight log entry to debrief "
                           "('flight_log').",
                 "remediation": {}},
                status=status.HTTP_400_BAD_REQUEST,
            )
        try:
            draft = flight_ops.generate_debrief(
                actor=request.user,
                student_id=request.data.get("student") or "me",
                flight_log_id=flight_log,
            )
        except flight_ops.FlightAIRefused as exc:
            return _refused_response(exc)
        return Response(_draft_response(draft), status=status.HTTP_201_CREATED)


class FlightDocumentListView(APIView):
    """
    GET /api/ai/flight/briefings/?student=<id|me>
    GET /api/ai/flight/debriefs/?student=<id|me>

    Only *published*, current-version documents, scoped to the named pilot.
    This is the only read path a student's browser uses for these documents;
    it filters on the draft's ``target``, so one pilot's list never contains
    another's.
    """

    permission_classes = [IsAuthenticated]

    def get(self, request, kind: str = ""):
        try:
            documents = flight_ops.visible_documents(
                actor=request.user,
                student_id=request.query_params.get("student") or "me",
                kind=kind,
            )
        except flight_ops.FlightAIRefused as exc:
            return _refused_response(exc)
        return Response({"items": [self._serialize(d) for d in documents]})

    @staticmethod
    def _serialize(draft) -> dict:
        body = draft.body or {}
        return {
            "id": draft.pk,
            "kind": draft.kind,
            "title": draft.title,
            "text": body.get("text", ""),
            "model_name": draft.model_name,
            "provider_name": draft.provider_name,
            "is_ai_generated": draft.is_ai_generated,
            "approved_by": (
                f"{draft.approved_by.first_name} {draft.approved_by.last_name}"
            ).strip() if draft.approved_by else "",
            "published_at": draft.published_at,
        }
