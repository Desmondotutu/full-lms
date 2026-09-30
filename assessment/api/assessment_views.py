"""
API views for TG-3.2: Assessment Delivery Engine.

Assessment CRUD, sections, accommodations, attempts, autosave, and submission.
"""
from uuid import uuid4

from django.utils import timezone
from django.db import transaction
from django.shortcuts import get_object_or_404
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from assessment.models import (
    Assessment,
    AssessmentSection,
    AssessmentSectionQuestion,
    AssessmentAccommodation,
    AssessmentAttempt,
    AttemptSnapshot,
    AttemptAnswer,
    AttemptAutosave,
    SubmissionReceipt,
)
from assessment.api.assessment_serializers import (
    AssessmentSerializer,
    AssessmentListSerializer,
    AssessmentSectionSerializer,
    AssessmentSectionQuestionSerializer,
    AssessmentAccommodationSerializer,
    AssessmentAttemptSerializer,
    AssessmentAttemptListSerializer,
    AttemptAnswerSerializer,
    AttemptSnapshotSerializer,
    AttemptAutosaveSerializer,
    SubmissionReceiptSerializer,
)
from core_platform.rbac import require_perm, Permission


# ── Assessment ─────────────────────────────────────────────────────────────────

class AssessmentViewSet(viewsets.ModelViewSet):
    """Full CRUD for assessments with publish/close lifecycle."""
    queryset = Assessment.objects.prefetch_related("sections", "sections__assigned_questions")
    serializer_class = AssessmentSerializer

    def get_serializer_class(self):
        if self.action == "list":
            return AssessmentListSerializer
        return AssessmentSerializer

    def get_queryset(self):
        qs = super().get_queryset()
        offering_id = self.request.query_params.get("course_offering_id")
        if offering_id:
            qs = qs.filter(course_offering_id=offering_id)
        if self.request.user.role == "student":
            qs = qs.filter(status="published")
        return qs

    @action(detail=True, methods=["post"])
    @require_perm(Permission.ASSESSMENT_CREATE)
    def publish(self, request, pk=None):
        """POST /api/assessments/{id}/publish/"""
        assessment = self.get_object()
        assessment.status = "published"
        assessment.save(update_fields=["status"])
        return Response({"status": "published"})

    @action(detail=True, methods=["post"])
    @require_perm(Permission.ASSESSMENT_CREATE)
    def close(self, request, pk=None):
        """POST /api/assessments/{id}/close/"""
        assessment = self.get_object()
        assessment.status = "closed"
        assessment.save(update_fields=["status"])
        return Response({"status": "closed"})

    @action(detail=True, methods=["get"])
    def preview(self, request, pk=None):
        """GET /api/assessments/{id}/preview/ — preview as a student would see it (no answers)."""
        assessment = self.get_object()
        serializer = AssessmentSerializer(assessment, context={"request": request})
        data = serializer.data
        # Strip answer-related data from sections/questions
        # Note: question_version is a FK ID in the section serializer,
        # not a nested dict, so answer keys are never present.
        # QA-GATE-3.1: The QuestionVersionSerializer role-aware get_answer_key
        # already returns None for students.
        return Response(data)


# ── Assessment Sections ───────────────────────────────────────────────────────

class AssessmentSectionViewSet(viewsets.ModelViewSet):
    """CRUD for assessment sections."""
    queryset = AssessmentSection.objects.prefetch_related("assigned_questions")
    serializer_class = AssessmentSectionSerializer

    def get_queryset(self):
        qs = super().get_queryset()
        assessment_id = self.request.query_params.get("assessment_id")
        if assessment_id:
            qs = qs.filter(assessment_id=assessment_id)
        return qs

    @action(detail=True, methods=["post"])
    @require_perm(Permission.ASSESSMENT_CREATE)
    def add_question(self, request, pk=None):
        """POST /api/sections/{id}/add_question/ — assign a question version to this section."""
        section = self.get_object()
        question_version_id = request.data.get("question_version_id")
        order = request.data.get("order", 0)
        override_points = request.data.get("override_points")

        if not question_version_id:
            return Response(
                {"error": "question_version_id is required"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        sq, created = AssessmentSectionQuestion.objects.get_or_create(
            section=section,
            question_version_id=question_version_id,
            defaults={"order": order, "override_points": override_points},
        )
        if not created and override_points is not None:
            sq.override_points = override_points
            sq.save(update_fields=["override_points"])

        return Response(
            AssessmentSectionQuestionSerializer(sq).data,
            status=status.HTTP_201_CREATED if created else status.HTTP_200_OK,
        )

    @action(detail=True, methods=["post"])
    @require_perm(Permission.ASSESSMENT_CREATE)
    def remove_question(self, request, pk=None):
        """POST /api/sections/{id}/remove_question/ — remove a question from this section."""
        section = self.get_object()
        sq_id = request.data.get("section_question_id")
        if not sq_id:
            return Response(
                {"error": "section_question_id is required"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        deleted, _ = section.assigned_questions.filter(id=sq_id).delete()
        return Response({"deleted": bool(deleted)})


# ── Assessment Accommodations ─────────────────────────────────────────────────

class AssessmentAccommodationViewSet(viewsets.ModelViewSet):
    """Per-student assessment accommodations."""
    queryset = AssessmentAccommodation.objects.select_related("student", "approved_by")
    serializer_class = AssessmentAccommodationSerializer

    def get_queryset(self):
        qs = super().get_queryset()
        assessment_id = self.request.query_params.get("assessment_id")
        if assessment_id:
            qs = qs.filter(assessment_id=assessment_id)
        return qs

    def perform_create(self, serializer):
        serializer.save(approved_by=self.request.user, approved_at=timezone.now())


# ── Attempts ──────────────────────────────────────────────────────────────────

class AssessmentAttemptViewSet(viewsets.ModelViewSet):
    """Attempt lifecycle: start, answer, autosave, submit."""
    queryset = AssessmentAttempt.objects.prefetch_related(
        "answers", "snapshot", "receipt",
    ).select_related("assessment", "student")
    serializer_class = AssessmentAttemptSerializer

    def get_serializer_class(self):
        if self.action == "list":
            return AssessmentAttemptListSerializer
        return AssessmentAttemptSerializer

    def get_queryset(self):
        qs = super().get_queryset()
        assessment_id = self.request.query_params.get("assessment_id")
        if assessment_id:
            qs = qs.filter(assessment_id=assessment_id)
        # Students only see their own attempts
        if self.request.user.role == "student":
            qs = qs.filter(student=self.request.user)
        return qs

    @action(detail=False, methods=["post"])
    def start(self, request):
        """POST /api/attempts/start/ — begin a new attempt.

        Requires: assessment_id in the request body.
        Creates the attempt, an immutable snapshot, and returns the full attempt with questions.
        """
        assessment_id = request.data.get("assessment_id")
        if not assessment_id:
            return Response(
                {"error": "assessment_id is required"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        assessment = get_object_or_404(
            Assessment.objects.prefetch_related(
                "sections", "sections__assigned_questions__question_version__answer_key",
            ),
            id=assessment_id,
        )

        if not assessment.is_available():
            return Response(
                {"error": "Assessment is not currently available."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        # Access code gate (Blackboard parity row #29)
        expected_code = (assessment.access_code or "").strip()
        if expected_code:
            provided = (request.data.get("access_code") or "").strip()
            if provided != expected_code:
                return Response(
                    {"error": "Invalid or missing access code."},
                    status=status.HTTP_403_FORBIDDEN,
                )

        # Check attempt count (honours per-student exceptions, row #61)
        existing = AssessmentAttempt.objects.filter(
            assessment=assessment, student=request.user,
        ).count()
        from assessment.services.exception_service import attempt_limit_reached
        if attempt_limit_reached(assessment, request.user, existing):
            return Response(
                {"error": "Maximum attempts reached."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        # Calculate deadline with accommodations
        base_minutes = assessment.time_limit_minutes
        effective_minutes = base_minutes
        accs = AssessmentAccommodation.objects.filter(
            assessment=assessment, student=request.user,
        )
        for acc in accs:
            effective_minutes = acc.effective_time_limit(effective_minutes)

        deadline = timezone.now() + timezone.timedelta(
            minutes=effective_minutes or 120,
        )

        with transaction.atomic():
            attempt = AssessmentAttempt.objects.create(
                assessment=assessment,
                student=request.user,
                attempt_number=existing + 1,
                deadline_at=deadline,
            )

            # Build snapshot data
            snapshot_data = {
                "title": assessment.title,
                "sections": [],
            }
            for section in assessment.sections.all():
                sec_data = {
                    "title": section.title,
                    "instructions": section.instructions,
                    "page_breaks": section.page_breaks,
                    "questions": [],
                }
                for sq in section.assigned_questions.all():
                    qv = sq.question_version
                    q_data = {
                        "id": qv.id,
                        "stem": qv.content.get("stem", ""),
                        "options": qv.content.get("options", []),
                        "question_type": qv.question.question_type,
                        "points": str(sq.effective_points),
                    }
                    sec_data["questions"].append(q_data)
                snapshot_data["sections"].append(sec_data)

            AttemptSnapshot.objects.create(
                attempt=attempt,
                assessment_data=snapshot_data,
                randomization_seed=uuid4().hex,
            )

        return Response(
            AssessmentAttemptSerializer(attempt).data,
            status=status.HTTP_201_CREATED,
        )

    @action(detail=True, methods=["post"])
    def submit(self, request, pk=None):
        """POST /api/attempts/{id}/submit/ — final submission."""
        attempt = self.get_object()
        if attempt.status != "in_progress":
            return Response(
                {"error": f"Cannot submit — status is '{attempt.status}'."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        idempotency_key = request.data.get("idempotency_key")
        if not idempotency_key:
            return Response(
                {"error": "idempotency_key is required."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if attempt.idempotency_key == idempotency_key:
            return Response(
                AssessmentAttemptSerializer(attempt).data,
            )  # idempotent — already submitted

        attempt.status = "submitted"
        attempt.submitted_at = timezone.now()
        attempt.idempotency_key = idempotency_key
        attempt.save()

        # Count and create receipt
        answers = attempt.answers.all()
        answered = answers.filter(status__in=["saved", "submitted", "flagged"]).count()
        flagged = answers.filter(status="flagged").count()

        SubmissionReceipt.objects.create(
            attempt=attempt,
            receipt_id=uuid4().hex,
            sections_completed=attempt.assessment.sections.count(),
            total_questions=answers.count(),
            questions_answered=answered,
            questions_flagged=flagged,
            time_spent_total_seconds=attempt.accumulated_time_seconds,
        )

        return Response(AssessmentAttemptSerializer(attempt).data)

    @action(detail=True, methods=["post"])
    def record_activity(self, request, pk=None):
        """POST /api/attempts/{id}/record_activity/ — heartbeat to extend grace period."""
        attempt = self.get_object()
        attempt.record_activity()
        return Response({
            "last_activity_at": attempt.last_activity_at,
            "remaining_seconds": attempt.remaining_seconds,
        })

    @action(detail=True, methods=["post"])
    def autosave(self, request, pk=None):
        """POST /api/attempts/{id}/autosave/ — idempotent autosave.

        Body: {idempotency_key, answers: [{question_version_id, answer_data, ...}]}
        """
        attempt = self.get_object()
        if attempt.status != "in_progress":
            return Response(
                {"error": "Attempt is not in progress."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        key = request.data.get("idempotency_key")
        if not key:
            return Response(
                {"error": "idempotency_key is required."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        # Check for duplicate autosave
        if AttemptAutosave.objects.filter(idempotency_key=key).exists():
            return Response({"status": "already_saved", "idempotency_key": key})

        answers_data = request.data.get("answers", [])
        saved_versions = {}

        for ans_data in answers_data:
            qv_id = ans_data.get("question_version_id")
            if not qv_id:
                continue

            answer, _ = AttemptAnswer.objects.update_or_create(
                attempt=attempt,
                question_version_id=qv_id,
                defaults={
                    "answer_data": ans_data.get("answer_data"),
                    "status": ans_data.get("status", "saved"),
                    "section_order": ans_data.get("section_order", 0),
                    "question_order": ans_data.get("question_order", 0),
                    "time_spent_seconds": ans_data.get("time_spent_seconds", 0),
                },
            )
            answer.save_version += 1
            answer.last_saved_at = timezone.now()
            answer.save(update_fields=["save_version", "last_saved_at"])
            saved_versions[str(qv_id)] = answer.save_version

        # Record the autosave
        AttemptAutosave.objects.create(
            attempt=attempt,
            idempotency_key=key,
            saved_state={"current_section": attempt.current_section_order},
            answers_saved=saved_versions,
        )

        attempt.record_activity()
        return Response({
            "status": "saved",
            "idempotency_key": key,
            "answers_saved": saved_versions,
        })


# ── Attempt Answers ──────────────────────────────────────────────────────────

class AttemptAnswerViewSet(viewsets.ModelViewSet):
    """Individual answer management within an attempt."""
    queryset = AttemptAnswer.objects.select_related("question_version")
    serializer_class = AttemptAnswerSerializer

    def get_queryset(self):
        qs = super().get_queryset()
        attempt_id = self.request.query_params.get("attempt_id")
        if attempt_id:
            qs = qs.filter(attempt_id=attempt_id)
        # Students only see their own answers
        if self.request.user.role == "student":
            qs = qs.filter(attempt__student=self.request.user)
        return qs


# ── Submission Receipts ──────────────────────────────────────────────────────

class SubmissionReceiptViewSet(viewsets.ReadOnlyModelViewSet):
    """Read-only access to submission receipts."""
    queryset = SubmissionReceipt.objects.select_related("attempt")
    serializer_class = SubmissionReceiptSerializer
