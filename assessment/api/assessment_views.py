"""
API views for TG-3.2: Assessment Delivery Engine.

Assessment CRUD, sections, accommodations, attempts, autosave, and submission.
"""
from uuid import uuid4

from django.db import models, transaction
from django.db.models import Q
from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from assessment.api.assessment_serializers import (
    AssessmentAccommodationSerializer,
    AssessmentAttemptListSerializer,
    AssessmentAttemptSerializer,
    AssessmentListSerializer,
    AssessmentSectionQuestionSerializer,
    AssessmentSectionSerializer,
    AssessmentSerializer,
    AttemptAnswerSerializer,
    SubmissionReceiptSerializer,
)
from assessment.models import (
    Assessment,
    AssessmentAccommodation,
    AssessmentAttempt,
    AssessmentSection,
    AssessmentSectionQuestion,
    AttemptAnswer,
    AttemptAutosave,
    AttemptSnapshot,
    SubmissionReceipt,
)
from core_platform.rbac import Permission, require_perm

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

    @action(detail=True, methods=["get"], url_path="question-analysis")
    @require_perm(Permission.ASSESSMENT_GRADE)
    def question_analysis(self, request, pk=None):
        """GET /api/assessments/{id}/question-analysis/ — difficulty and
        discrimination per question (Blackboard Question Analysis parity).

        Needs ``assessment.grade``: statistics over everyone's attempts
        are staff data even when the individual results are not.
        """
        from assessment.services.auto_grader import question_analysis
        return Response(question_analysis(self.get_object()))

    @action(detail=True, methods=["get", "post"])
    def preview(self, request, pk=None):
        """GET preview shape; POST starts a flagged preview attempt."""
        assessment = self.get_object()
        if request.method == "POST":
            if request.user.role not in (
                "instructor", "institution_admin", "platform_admin",
            ):
                return Response(
                    {"error": "Only staff can start a preview attempt."},
                    status=status.HTTP_403_FORBIDDEN,
                )
            from assessment.services.quiz_delivery_service import (
                create_preview_attempt,
            )
            attempt = create_preview_attempt(assessment, request.user)
            return Response(
                AssessmentAttemptSerializer(attempt, context={"request": request}).data,
                status=status.HTTP_201_CREATED,
            )
        serializer = AssessmentSerializer(assessment, context={"request": request})
        return Response(serializer.data)

    @action(detail=True, methods=["post"])
    @require_perm(Permission.ASSESSMENT_GRADE)
    def regrade(self, request, pk=None):
        """POST /api/assessments/{id}/regrade/ — regrade all attempts."""
        from assessment.models import AssessmentAttempt
        from assessment.services.quiz_delivery_service import regrade_attempt
        assessment = self.get_object()
        attempts = AssessmentAttempt.objects.filter(
            assessment=assessment, is_preview=False,
        ).exclude(status="in_progress")
        results = []
        for attempt in attempts:
            report = regrade_attempt(attempt)
            attempt.refresh_from_db()
            results.append({
                "attempt": attempt.id,
                "total_score": (
                    str(attempt.total_score)
                    if attempt.total_score is not None else None
                ),
                "percentage": (
                    str(attempt.percentage)
                    if attempt.percentage is not None else None
                ),
                "grading": report,
            })
        return Response({"attempts": len(results), "results": results})

    @action(detail=True, methods=["get"], url_path=r"reports/(?P<kind>[a-z]+)")
    @require_perm(Permission.ASSESSMENT_GRADE)
    def reports(self, request, pk=None, kind=None):
        """GET /api/assessments/{id}/reports/attempts|grades|responses|statistics/."""
        from assessment.services.quiz_delivery_service import reports
        if kind not in ("attempts", "grades", "responses", "statistics"):
            return Response(
                {"error": "Unknown report kind."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        return Response(reports(self.get_object(), kind, viewer=request.user))

    @action(detail=True, methods=["post"], url_path="release-grades")
    @require_perm(Permission.GRADEBOOK_EDIT)
    def release_grades(self, request, pk=None):
        """POST /api/assessments/{id}/release-grades/ — post the grades.

        P1 (E18): until this is called, blind/parallel grading masks
        student identity from graders in every grading/results API.
        Releasing stamps ``grades_released_at``; afterwards staff with
        the release permission (gradebook.edit) see identities again.
        Idempotent: releasing twice keeps the first timestamp.
        """
        assessment = self.get_object()
        if assessment.grades_released_at is None:
            assessment.grades_released_at = timezone.now()
            assessment.save(update_fields=["grades_released_at"])
        return Response({
            "assessment": assessment.id,
            "anonymous_grading": assessment.anonymous_grading,
            "grades_released_at": assessment.grades_released_at,
        })

    @action(detail=True, methods=["post"], url_path="assign-graders")
    @require_perm(Permission.ASSESSMENT_GRADE)
    def assign_graders(self, request, pk=None):
        """POST /api/assessments/{id}/assign-graders/ — parallel grading.

        Body: {primary_grader_id, secondary_grader_id, attempt_id?}.
        Without attempt_id the pair is assigned to every submitted
        attempt. The two graders must be distinct people (E20).
        """
        from accounts.models.custom_user import CustomUser
        from assessment.services.grading_modes import (
            assign_parallel_graders,
            student_identity,
        )

        assessment = self.get_object()
        primary_id = request.data.get("primary_grader_id")
        secondary_id = request.data.get("secondary_grader_id")
        if not primary_id or not secondary_id:
            return Response(
                {"error": "primary_grader_id and secondary_grader_id "
                          "are required."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        primary = CustomUser.objects.filter(pk=primary_id).first()
        secondary = CustomUser.objects.filter(pk=secondary_id).first()
        if primary is None or secondary is None:
            return Response(
                {"error": "Grader not found."},
                status=status.HTTP_404_NOT_FOUND,
            )
        attempt = None
        attempt_id = request.data.get("attempt_id")
        if attempt_id:
            attempt = AssessmentAttempt.objects.filter(
                pk=attempt_id, assessment=assessment).first()
            if attempt is None:
                return Response(
                    {"error": "Attempt not found for this assessment."},
                    status=status.HTTP_404_NOT_FOUND,
                )
        try:
            rows = assign_parallel_graders(
                assessment, primary, secondary,
                assigned_by=request.user, attempt=attempt)
        except ValueError as exc:
            return Response(
                {"error": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response({
            "assessment": assessment.id,
            "assignments": [
                {
                    "attempt": row.attempt_id,
                    "student_name": student_identity(
                        assessment, request.user, row.attempt,
                    )["student_name"],
                    "grader": row.grader_id,
                    "grader_name": (
                        row.grader.get_full_name() or row.grader.email),
                    "role": row.role,
                }
                for row in rows
            ],
        }, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=["get"], url_path="grader-assignments")
    @require_perm(Permission.ASSESSMENT_GRADE)
    def grader_assignments(self, request, pk=None):
        """GET /api/assessments/{id}/grader-assignments/ — who grades what,
        with student identity masked under anonymous grading."""
        from assessment.models import ParallelGradingAssignment
        from assessment.services.grading_modes import student_identity

        assessment = self.get_object()
        rows = (
            ParallelGradingAssignment.objects.filter(
                attempt__assessment=assessment)
            .select_related("attempt__student", "grader")
            .order_by("attempt_id", "role"))
        return Response({
            "assessment": assessment.id,
            "assignments": [
                {
                    "attempt": row.attempt_id,
                    "student_name": student_identity(
                        assessment, request.user, row.attempt,
                    )["student_name"],
                    "grader": row.grader_id,
                    "grader_name": (
                        row.grader.get_full_name() or row.grader.email),
                    "role": row.role,
                }
                for row in rows
            ],
        })

    @action(detail=True, methods=["get"], url_path="manual-grading-queue")
    @require_perm(Permission.ASSESSMENT_GRADE)
    def manual_grading_queue(self, request, pk=None):
        """GET /api/assessments/{id}/manual-grading-queue/ — submitted
        attempts awaiting/undergoing manual grading, identity masked
        under blind/parallel grading until grades are released."""
        from assessment.services.grading_modes import manual_grading_queue

        assessment = self.get_object()
        return Response({
            "assessment": assessment.id,
            "anonymous_grading": assessment.anonymous_grading,
            "grades_released_at": assessment.grades_released_at,
            "queue": manual_grading_queue(assessment, request.user),
        })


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
        """POST /api/assessment-sections/{id}/add_question/ — assign a question version to this section."""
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
        """POST /api/assessment-sections/{id}/remove_question/ — remove a question from this section."""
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

def _reject_if_invalid(instance):
    """Run the model's ``clean()`` and report failures as HTTP 400.

    ``full_clean`` raises Django's ``ValidationError``, which DRF does
    not translate — without this the row #23/#24 credential rule would
    reach the client as a 500.
    """
    from django.core.exceptions import ValidationError as DjangoValidationError
    from rest_framework.exceptions import ValidationError as DRFValidationError

    try:
        instance.full_clean(exclude=["assessment", "student"])
    except DjangoValidationError as exc:
        raise DRFValidationError(exc.message_dict)


class AssessmentAccommodationViewSet(viewsets.ModelViewSet):
    """Per-student assessment accommodations.

    Sprint 27 (rows #23–24): the aviation types (medical certificate,
    flight currency) go through the model's ``clean()`` as well as the
    serializer, so the invariant holds no matter which path writes the
    row.
    """
    queryset = AssessmentAccommodation.objects.select_related("student", "approved_by")
    serializer_class = AssessmentAccommodationSerializer

    STAFF_ROLES = ("instructor", "institution_admin", "platform_admin")

    def get_queryset(self):
        qs = super().get_queryset()
        assessment_id = self.request.query_params.get("assessment_id")
        if assessment_id:
            qs = qs.filter(assessment_id=assessment_id)
        student_id = self.request.query_params.get("student_id")
        if student_id:
            qs = qs.filter(student_id=student_id)
        # P0c: an accommodation (and its reason) is the student's private
        # record. Non-staff only ever see their own rows — the student_id
        # filter above can narrow that further, never widen it.
        if not self._is_staff():
            qs = qs.filter(student=self.request.user)
        return qs

    def _is_staff(self):
        """System staff, or course staff for the target assessment.

        The panel is shown on course ``isStaff`` (teaching assignments,
        TOE roles, admin-wide staff), so the write gate must accept the
        same people or Delete/Create silently 403 for them.
        """
        user = self.request.user
        if user.role in self.STAFF_ROLES:
            return True
        assessment_id = (
            self.request.data.get("assessment")
            or self.request.query_params.get("assessment_id")
        )
        if not assessment_id and self.kwargs.get("pk"):
            assessment_id = (
                AssessmentAccommodation.objects.filter(pk=self.kwargs["pk"])
                .values_list("assessment_id", flat=True).first()
            )
        if not assessment_id:
            return False
        course_id = (
            Assessment.objects.filter(pk=assessment_id)
            .values_list("course_offering__course_id", flat=True).first()
        )
        if not course_id:
            return False
        from academic.services.course_access import course_access
        return course_access(user, course_id).is_staff

    def _deny_non_staff(self):
        # Granting yourself extra time must not be a self-service action:
        # writes are staff-only, reads are scoped in get_queryset.
        if not self._is_staff():
            return Response(
                {"error": "Only staff can change accommodations."},
                status=status.HTTP_403_FORBIDDEN,
            )
        return None

    def create(self, request, *args, **kwargs):
        return self._deny_non_staff() or super().create(request, *args, **kwargs)

    def update(self, request, *args, **kwargs):
        return self._deny_non_staff() or super().update(request, *args, **kwargs)

    def partial_update(self, request, *args, **kwargs):
        return self._deny_non_staff() or super().partial_update(
            request, *args, **kwargs)

    def destroy(self, request, *args, **kwargs):
        return self._deny_non_staff() or super().destroy(request, *args, **kwargs)

    @transaction.atomic
    def perform_create(self, serializer):
        # Wrapped in a transaction: ``clean()`` runs after the serializer
        # has filled the row, and a rejected accommodation must not be
        # left behind as a half-written grant.
        instance = serializer.save(
            approved_by=self.request.user, approved_at=timezone.now())
        _reject_if_invalid(instance)

    @transaction.atomic
    def perform_update(self, serializer):
        instance = serializer.save()
        _reject_if_invalid(instance)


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

    STAFF_ROLES = ("instructor", "institution_admin", "platform_admin")

    def get_queryset(self):
        qs = super().get_queryset()
        assessment_id = self.request.query_params.get("assessment_id")
        if assessment_id:
            qs = qs.filter(assessment_id=assessment_id)
        # Students only see their own attempts — plus the group attempts
        # of the groups they belong to (Sprint 27, row #5): a shared
        # attempt is as much theirs as the one they started themselves.
        if self.request.user.role not in self.STAFF_ROLES:
            from assessment.services.group_attempt_service import (
                member_group_ids,
            )
            qs = qs.filter(
                is_preview=False,
            ).filter(
                models.Q(student=self.request.user)
                | models.Q(group_id__in=member_group_ids(self.request.user))
            )
        return qs

    def _deny_non_staff(self):
        if self.request.user.role not in self.STAFF_ROLES:
            return Response(
                {"error": "Only staff can change attempts directly."},
                status=status.HTTP_403_FORBIDDEN,
            )
        return None

    def create(self, request, *args, **kwargs):
        denied = self._deny_non_staff()
        if denied:
            return denied
        return super().create(request, *args, **kwargs)

    def update(self, request, *args, **kwargs):
        denied = self._deny_non_staff()
        if denied:
            return denied
        return super().update(request, *args, **kwargs)

    def partial_update(self, request, *args, **kwargs):
        denied = self._deny_non_staff()
        if denied:
            return denied
        return super().partial_update(request, *args, **kwargs)

    def destroy(self, request, *args, **kwargs):
        denied = self._deny_non_staff()
        if denied:
            return denied
        return super().destroy(request, *args, **kwargs)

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

        # Group assessments (Sprint 27, row #5): resolve the student's
        # group first — an unresolvable one is an authoring error, not a
        # reason to silently hand out a private attempt.
        from assessment.services.group_attempt_service import (
            group_attempt_limit_reached,
            group_for,
            shared_attempt,
        )
        group = group_for(assessment, request.user)
        if assessment.group_assignment and group is None:
            return Response(
                {"error": "You are not in a group for this group "
                          "assessment."},
                status=status.HTTP_403_FORBIDDEN,
            )

        from assessment.services import quiz_delivery_service
        now = timezone.now()
        settings = quiz_delivery_service.effective_settings(
            assessment, request.user, now=now,
        )
        # Access code gate (Blackboard parity row #29), with override code.
        expected_code = ((settings or {}).get("access_code") or "").strip()
        provided_code = (request.data.get("access_code") or "").strip()
        if expected_code and provided_code != expected_code:
            return Response(
                {"error": "Invalid or missing access code."},
                status=status.HTTP_403_FORBIDDEN,
            )
        access_reasons = quiz_delivery_service.check_access_rules(
            assessment, request.user, provided_code=provided_code,
            request=request, now=now,
        )
        # The code check above already passed; drop duplicate code reason.
        access_reasons = [
            r for r in access_reasons if "access code" not in r.lower()
        ]
        if access_reasons:
            return Response(
                {"error": access_reasons[0]},
                status=status.HTTP_403_FORBIDDEN,
            )

        if group is not None:
            # One attempt per group: a member reopening start() gets the
            # group's attempt back, never a second one. A fresh attempt
            # (resume case) is only created when the previous one is no
            # longer in progress.
            live = shared_attempt(assessment, group)
            if live is not None and live.status == "in_progress":
                return Response(
                    AssessmentAttemptSerializer(live, context={"request": request}).data,
                    status=status.HTTP_200_OK,
                )
            # Number the group's attempts monotonically. Using each
            # member's personal count would collide with the
            # (assessment, student, attempt_number) uniqueness rule the
            # moment one member starts twice.
            existing = AssessmentAttempt.objects.filter(
                assessment=assessment, group=group,
            ).count()
            if group_attempt_limit_reached(assessment, group, existing):
                return Response(
                    {"error": "Maximum attempts reached for this group."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
        else:
            # Check attempt count (honours per-student exceptions, row #61)
            existing = AssessmentAttempt.objects.filter(
                assessment=assessment, student=request.user,
            ).count()
            from assessment.services.exception_service import attempt_limit_reached
            override = settings.get("override")
            override_max = override.max_attempts if override is not None else None
            if override_max is not None:
                limit_reached = bool(override_max) and existing >= override_max
            else:
                limit_reached = attempt_limit_reached(
                    assessment, request.user, existing,
                )
            if limit_reached:
                return Response(
                    {"error": "Maximum attempts reached."},
                    status=status.HTTP_400_BAD_REQUEST,
                )

        # Calculate deadline with overrides and accommodations
        base_minutes = settings.get("time_limit_minutes")
        effective_minutes = base_minutes
        accs = AssessmentAccommodation.objects.filter(
            assessment=assessment, student=request.user,
        )
        for acc in accs:
            effective_minutes = acc.effective_time_limit(effective_minutes)

        # Course-wide accommodation (T-BB-07): extra time applied to every
        # learner in the offering, on top of per-assessment accommodations.
        offering = assessment.course_offering
        if offering is not None and offering.accommodation_extra_time_minutes:
            effective_minutes = (effective_minutes or 0) + offering.accommodation_extra_time_minutes

        deadline = timezone.now() + timezone.timedelta(
            minutes=effective_minutes or 120,
        )
        if settings.get("close_at") and deadline > settings["close_at"]:
            deadline = settings["close_at"]

        with transaction.atomic():
            attempt = AssessmentAttempt.objects.create(
                assessment=assessment,
                student=request.user,
                group=group,
                attempt_number=existing + 1,
                deadline_at=deadline,
            )

            # Build frozen snapshot data (configured slots / random sets or
            # legacy section assignments).
            seed = uuid4().hex
            snapshot_data = quiz_delivery_service.build_snapshot_data(
                assessment, seed=seed,
            )
            AttemptSnapshot.objects.create(
                attempt=attempt,
                assessment_data=snapshot_data,
                randomization_seed=seed,
            )
            slot_rows = quiz_delivery_service.attach_engine(
                attempt, assessment, snapshot_data, seed=seed, user=request.user,
            )
            if assessment.attempt_on_last and not group:
                previous = AssessmentAttempt.objects.filter(
                    assessment=assessment, student=request.user,
                    is_preview=False,
                ).exclude(pk=attempt.pk).exclude(status="in_progress").order_by(
                    "-submitted_at", "-id",
                ).first()
                if previous is not None:
                    by_version = {s.question_version_id: s for s in slot_rows}
                    for old_answer in previous.answers.all():
                        slot = by_version.get(old_answer.question_version_id)
                        if slot is None:
                            continue
                        try:
                            quiz_delivery_service.save_slot_answer(
                                attempt, slot.slot_number,
                                old_answer.answer_data or {},
                                action="save", user=request.user,
                            )
                        except ValueError:
                            continue

        return Response(
            AssessmentAttemptSerializer(attempt, context={"request": request}).data,
            status=status.HTTP_201_CREATED,
        )

    @action(detail=True, methods=["post"])
    def submit(self, request, pk=None):
        """POST /api/attempts/{id}/submit/ — final submission."""
        attempt = self.get_object()

        idempotency_key = request.data.get("idempotency_key")
        if not idempotency_key:
            return Response(
                {"error": "idempotency_key is required."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        # The replay check runs BEFORE the status guard: a client whose
        # first submit succeeded but whose response was lost must be able
        # to retry and get 200 again, not 400 "cannot submit".
        if attempt.idempotency_key == idempotency_key:
            payload = AssessmentAttemptSerializer(attempt, context={"request": request}).data
            payload["grading"] = {"replayed": True}
            return Response(payload)

        if attempt.status != "in_progress":
            return Response(
                {"error": f"Cannot submit — status is '{attempt.status}'."},
                status=status.HTTP_400_BAD_REQUEST,
            )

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

        # Sprint 27 — score the objective part at submission. Manual
        # questions leave the attempt totals null until a marker posts
                # (see auto_grader.grade_attempt); the report rides along so the
        # client can say "scored 8 of 10, 2 awaiting marking" honestly.
        if attempt.attempt_slots.exists():
            from assessment.services.quiz_delivery_service import grade_attempt_engine
            grading = grade_attempt_engine(attempt)
        else:
            from assessment.services.auto_grader import grade_attempt
            grading = grade_attempt(attempt)
        attempt.refresh_from_db()

        payload = AssessmentAttemptSerializer(attempt, context={"request": request}).data
        payload["grading"] = grading
        return Response(payload)

    @action(detail=True, methods=["post"], url_path="apply-group-score")
    @require_perm(Permission.ASSESSMENT_GRADE)
    def apply_group_score(self, request, pk=None):
        """POST /api/attempts/{id}/apply-group-score/ — fan the group's
        score out to every member's gradebook row (row #5).

        The shared attempt produced one score; this is the step that makes
        it count for everyone. Reuses ``group_service.apply_group_grade``
        so per-member overrides (excused, individual adjustments, row #46)
        work exactly as they do for any other group assignment.
        """
        attempt = self.get_object()
        if attempt.group_id is None:
            return Response(
                {"error": "This attempt is not a group attempt."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if attempt.total_score is None:
            return Response(
                {"error": "The attempt has no score yet — grade it first."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        component_id = request.data.get("component")
        if not component_id:
            return Response(
                {"error": "component is required."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        from academic.models.gradebook import AssessmentComponent
        from academic.services import group_service

        component = AssessmentComponent.objects.filter(
            pk=component_id,
            course_offering_id=attempt.assessment.course_offering_id,
        ).first()
        if component is None:
            return Response(
                {"error": "Component not found in this course offering."},
                status=status.HTTP_404_NOT_FOUND,
            )

        overrides = request.data.get("overrides") or {}
        if not isinstance(overrides, dict):
            return Response(
                {"error": "overrides must be an object keyed by enrollment id."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        # JSON object keys are strings — normalise so {"12": ...} hits
        # enrollment 12 instead of being silently ignored.
        normalised = {int(k): v for k, v in overrides.items()}

        try:
            entries = group_service.apply_group_grade(
                group=attempt.group,
                component=component,
                score=attempt.total_score,
                overrides=normalised,
                actor=request.user,
            )
        except PermissionError as exc:
            return Response({"error": str(exc)},
                            status=status.HTTP_403_FORBIDDEN)

        return Response({
            "group": attempt.group_id,
            "component": component.id,
            "score": str(attempt.total_score),
            "members_graded": len(entries),
        })

    @action(detail=True, methods=["post"])
    @require_perm(Permission.ASSESSMENT_GRADE)
    def regrade(self, request, pk=None):
        """POST /api/attempts/{id}/regrade/ — re-run objective scoring.

        For when an answer key was wrong and has been fixed: grading is
        idempotent, so this overwrites the previous numbers from the
        immutable snapshot rather than stacking on top of them.
        """
        attempt = self.get_object()
        from assessment.services.quiz_delivery_service import is_staff_user
        if not is_staff_user(request.user, attempt.assessment):
            return Response(
                {"error": "Only staff can regrade attempts."},
                status=status.HTTP_403_FORBIDDEN,
            )
        if attempt.attempt_slots.exists():
            from assessment.services.quiz_delivery_service import regrade_attempt
            grading = regrade_attempt(attempt)
        else:
            from assessment.services.auto_grader import grade_attempt
            grading = grade_attempt(attempt)
        attempt.refresh_from_db()
        payload = AssessmentAttemptSerializer(attempt, context={"request": request}).data
        payload["grading"] = grading
        return Response(payload)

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

    @action(detail=True, methods=["post"], url_path="check-overdue")
    def check_overdue(self, request, pk=None):
        """POST /api/attempts/{id}/check-overdue/ — apply overdue policy."""
        from assessment.services.quiz_delivery_service import check_overdue
        attempt = self.get_object()
        result = check_overdue(attempt)
        attempt.refresh_from_db()
        payload = {"result": result}
        payload.update(AssessmentAttemptSerializer(attempt, context={"request": request}).data)
        return Response(payload)

    @action(detail=True, methods=["get"])
    def layout(self, request, pk=None):
        """GET /api/attempts/{id}/layout/ — pages and slots without answers."""
        from assessment.services.question_engine import render_question
        from assessment.services.quiz_delivery_service import attempt_seed

        attempt = self.get_object()
        saved = {
            a.question_version_id: a for a in attempt.answers.all()
        }
        pages = {}
        for slot in attempt.attempt_slots.select_related(
            "question_version__question", "question_attempt",
        ).order_by("page", "sort_order", "slot_number"):
            # P1 (E2): option order derives from the attempt seed, so
            # every layout/resume call shows the identical paper.
            rendered = render_question(
                slot.question_version,
                seed=attempt_seed(attempt),
                shuffle_options=bool(attempt.assessment.shuffle_options),
            )
            qa = slot.question_attempt
            answer_row = saved.get(slot.question_version_id)
            page = pages.setdefault(slot.page, {"page": slot.page, "slots": []})
            page["slots"].append({
                "slot_number": slot.slot_number,
                "page": slot.page,
                "max_mark": str(slot.max_mark),
                "question": rendered,
                "state": qa.current_state if qa else "todo",
                "flagged": bool(qa.flagged) if qa else False,
                # Resume support: the student's own saved answer.
                "answer_data": (
                    answer_row.answer_data if answer_row is not None else None
                ),
                "fraction": (
                    str(qa.final_fraction)
                    if qa and qa.final_fraction is not None else None
                ),
            })
        return Response({
            "attempt": attempt.id,
            "assessment": attempt.assessment_id,
            "assessment_title": attempt.assessment.title,
            "status": attempt.status,
            "is_preview": attempt.is_preview,
            "deadline_at": attempt.deadline_at,
            "remaining_seconds": attempt.remaining_seconds,
            "behaviour": attempt.assessment.question_behaviour,
            "questions_per_page": attempt.assessment.questions_per_page,
            "pages": [pages[k] for k in sorted(pages)],
        })

    @action(detail=True, methods=["post"], url_path=r"page/(?P<page>[0-9]+)/save")
    def page_save(self, request, pk=None, page=None):
        """POST /api/attempts/{id}/page/{n}/save/ — idempotent page save."""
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
        existing = AttemptAutosave.objects.filter(idempotency_key=key).first()
        if existing is not None:
            return Response({
                "status": "already_saved", "idempotency_key": key,
                "answers_saved": existing.answers_saved,
            })
        from assessment.services.quiz_delivery_service import save_slot_answer
        page_number = int(page)
        page_slots = list(attempt.attempt_slots.filter(
            page=page_number,
        ).order_by("slot_number"))
        items = request.data.get("answers")
        if items is None:
            items = [{
                "slot_number": request.data.get("slot_number"),
                "answer_data": request.data.get("answer_data") or {},
                "sequence_number": request.data.get("sequence_number"),
            }]
        saved_versions = {}
        errors = []
        for index, item in enumerate(items or []):
            slot_number = item.get("slot_number")
            if slot_number is None:
                if index < len(page_slots):
                    slot_number = page_slots[index].slot_number
                else:
                    continue
            seq = item.get("sequence_number")
            try:
                step, answer = save_slot_answer(
                    attempt, int(slot_number), item.get("answer_data") or {},
                    action=item.get("action", "save"),
                    # No client sequence: the engine assigns the next one.
                    # A derived default collided on the second autosave of
                    # the same page and silently dropped the newer answer.
                    sequence_number=int(seq) if seq is not None else None,
                    user=request.user,
                )
            except PermissionError as exc:
                return Response(
                    {"error": str(exc)}, status=status.HTTP_403_FORBIDDEN,
                )
            except (ValueError, ArithmeticError) as exc:
                errors.append({"slot_number": slot_number, "error": str(exc)})
                continue
            saved_versions[str(slot_number)] = {
                "step": step.sequence_number,
                "state": step.state,
                "response": step.response,
                "answer_version": answer.save_version,
            }
        if errors:
            return Response(
                {"error": "Some answers could not be saved.", "details": errors},
                status=status.HTTP_400_BAD_REQUEST,
            )
        AttemptAutosave.objects.create(
            attempt=attempt, idempotency_key=key,
            saved_state={"page": page_number},
            answers_saved=saved_versions,
        )
        return Response({
            "status": "saved", "idempotency_key": key, "page": page_number,
            "answers_saved": saved_versions,
        })

    @action(detail=True, methods=["get"])
    def review(self, request, pk=None):
        """GET /api/attempts/{id}/review/ — matrix-filtered review."""
        from assessment.services.quiz_delivery_service import review_payload
        attempt = self.get_object()
        try:
            payload = review_payload(attempt, request.user)
        except PermissionError as exc:
            return Response(
                {"error": str(exc)}, status=status.HTTP_403_FORBIDDEN,
            )
        return Response(payload)

    @action(detail=True, methods=["post"], url_path="manual-grade")
    @require_perm(Permission.ASSESSMENT_GRADE)
    def manual_grade(self, request, pk=None):
        """POST /api/attempts/{id}/manual-grade/ — grade one slot."""
        from assessment.services.quiz_delivery_service import (
            is_staff_user,
            manual_grade_slot,
        )
        attempt = self.get_object()
        if not is_staff_user(request.user, attempt.assessment):
            return Response(
                {"error": "Only staff can grade attempts."},
                status=status.HTTP_403_FORBIDDEN,
            )
        slot_number = request.data.get("slot_number")
        if slot_number is None:
            return Response(
                {"error": "slot_number is required."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        try:
            fraction = request.data.get("fraction")
            step, grading = manual_grade_slot(
                attempt, int(slot_number), fraction,
                comment=request.data.get("comment", ""),
                grader=request.user,
                sequence_number=request.data.get("sequence_number"),
            )
        except PermissionError as exc:
            return Response(
                {"error": str(exc)}, status=status.HTTP_403_FORBIDDEN,
            )
        except (ValueError, ArithmeticError) as exc:
            return Response(
                {"error": str(exc)}, status=status.HTTP_400_BAD_REQUEST,
            )
        attempt.refresh_from_db()
        return Response({
            "step": {
                "sequence_number": step.sequence_number,
                "state": step.state,
                "fraction": str(step.fraction) if step.fraction is not None else None,
            },
            "grading": grading,
            "attempt": AssessmentAttemptSerializer(attempt, context={"request": request}).data,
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
    """Read-only access to submission receipts (assessment + assignment).

    Scoping (P0a): staff roles see every receipt and may filter with
    ``?student=<id>&assignment=<id>`` (``student_id``/``assignment_id``
    also accepted); everyone else sees only their own receipts.
    """

    queryset = SubmissionReceipt.objects.select_related(
        "attempt__assessment", "attempt__student",
        "assignment_submission__assignment",
        "assignment_submission__student",
    )
    serializer_class = SubmissionReceiptSerializer
    permission_classes = [IsAuthenticated]

    STAFF_ROLES = ("instructor", "institution_admin", "platform_admin")

    def get_queryset(self):
        qs = super().get_queryset()
        user = self.request.user
        if user.role not in self.STAFF_ROLES:
            qs = qs.filter(
                Q(attempt__student=user)
                | Q(assignment_submission__student=user)
            )
        student_id = (
            self.request.query_params.get("student")
            or self.request.query_params.get("student_id")
        )
        if student_id:
            qs = qs.filter(
                Q(attempt__student_id=student_id)
                | Q(assignment_submission__student_id=student_id)
            )
        assignment_id = (
            self.request.query_params.get("assignment")
            or self.request.query_params.get("assignment_id")
        )
        if assignment_id:
            qs = qs.filter(
                assignment_submission__assignment_id=assignment_id,
            )
        return qs.order_by("-submitted_at", "-id")

    @action(detail=True, methods=["get"], url_path="pdf")
    def pdf(self, request, pk=None):
        """GET /api/receipts/{id}/pdf/ — printable proof of submission.

        Works for both receipt kinds. (This router action is matched
        before the legacy explicit path in flexicash.urls, which only
        understood assessment-attempt receipts.)
        """
        from assessment.services.receipt_service import generate_receipt_pdf

        receipt = get_object_or_404(
            SubmissionReceipt.objects.select_related(
                "attempt__assessment__course_offering__course",
                "attempt__student",
                "assignment_submission__assignment__offering__course",
                "assignment_submission__student",
            ),
            pk=pk,
        )
        student = receipt.student
        is_owner = student is not None and student.id == request.user.id
        if not (is_owner or request.user.role in self.STAFF_ROLES):
            return Response(
                {"detail": "Not allowed."},
                status=status.HTTP_403_FORBIDDEN,
            )
        try:
            pdf = generate_receipt_pdf(receipt, viewer=request.user)
        except Exception:
            import logging
            logging.getLogger(__name__).exception("receipt pdf failed")
            return Response(
                {"detail": "PDF generation failed."},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )
        response = HttpResponse(pdf, content_type="application/pdf")
        response["Content-Disposition"] = (
            f'attachment; filename="receipt_{receipt.receipt_id[:12]}.pdf"'
        )
        return response
