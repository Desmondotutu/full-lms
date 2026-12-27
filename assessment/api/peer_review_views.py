"""
Peer review API (Blackboard parity row #32).

Staff:   POST /api/peer-reviews/distribute/   {assessment_id}
Student: GET  /api/peer-reviews/my_reviews/    → assigned reviews
         GET  /api/peer-reviews/received/      → anonymized feedback received
         GET  /api/peer-reviews/{id}/payload/  → anonymized attempt
         POST /api/peer-reviews/{id}/submit/    {score, rubric_scores, comments}
"""
import logging

from django.core.exceptions import ValidationError
from rest_framework import serializers, status, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from core_platform.rbac import Permission, require_perm
from assessment.models import Assessment, PeerReview
from assessment.services import peer_review_service

logger = logging.getLogger(__name__)


class PeerReviewSerializer(serializers.ModelSerializer):
    reviewer_name = serializers.CharField(
        source="reviewer.get_full_name", read_only=True,
    )
    attempt_student_name = serializers.SerializerMethodField()

    class Meta:
        model = PeerReview
        fields = [
            "id", "assessment", "reviewer", "reviewer_name",
            "reviewee_attempt", "attempt_student_name", "rubric", "status",
            "score", "rubric_scores", "comments", "submitted_at",
        ]
        read_only_fields = ["id", "status", "score", "rubric_scores",
                            "comments", "submitted_at"]

    def get_attempt_student_name(self, obj):
        # Staff-only anonymity mask (row #32): reviewers never receive this
        # field's value through review_payload; the list endpoint masks it.
        # P1 (E18): blind/parallel grading masks it for staff too, until
        # grades are released.
        from assessment.services.grading_modes import identity_masked, anon_label

        request = self.context.get("request")
        user = getattr(request, "user", None)
        if user and (
            user.role in ("institution_admin", "platform_admin")
            or obj.assessment.course_offering.instructor_id == user.id
        ):
            attempt = obj.reviewee_attempt
            if identity_masked(obj.assessment, user, attempt.student_id):
                return anon_label(attempt.id)
            return attempt.student.get_full_name()
        return None


class PeerReviewViewSet(viewsets.ReadOnlyModelViewSet):
    """Peer review assignments and submissions."""

    serializer_class = PeerReviewSerializer

    def get_queryset(self):
        user = self.request.user
        qs = PeerReview.objects.select_related(
            "assessment__course_offering", "reviewer", "reviewee_attempt__student",
        )
        assessment_id = self.request.query_params.get("assessment")
        if assessment_id:
            qs = qs.filter(assessment_id=assessment_id)
        if user.role in ("institution_admin", "platform_admin"):
            return qs
        if user.role == "instructor":
            return qs.filter(
                assessment__course_offering__instructor=user,
            )
        # students see only their own assignments
        return qs.filter(reviewer=user)

    @require_perm(Permission.COURSE_VIEW)
    def list(self, request, *args, **kwargs):
        return super().list(request, *args, **kwargs)

    @require_perm(Permission.COURSE_VIEW)
    def retrieve(self, request, *args, **kwargs):
        return super().retrieve(request, *args, **kwargs)

    @require_perm(Permission.COURSE_EDIT)
    @action(detail=False, methods=["post"])
    def distribute(self, request):
        assessment_id = request.data.get("assessment_id")
        if not assessment_id:
            return Response(
                {"detail": "assessment_id is required."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        assessment = Assessment.objects.filter(pk=assessment_id).first()
        if assessment is None:
            return Response(
                {"detail": "Assessment not found."}, status=404,
            )
        try:
            created = peer_review_service.distribute(
                assessment=assessment, actor=request.user,
            )
        except PermissionError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_403_FORBIDDEN)
        except ValidationError as exc:
            return Response(
                {"detail": exc.messages}, status=status.HTTP_400_BAD_REQUEST,
            )
        return Response({
            "created": len(created),
            "assessment_id": assessment.id,
        })

    @action(detail=False, methods=["get"])
    def my_reviews(self, request):
        """The requesting student's assigned (anonymized) reviews."""
        reviews = (
            self.get_queryset().filter(reviewer=request.user)
            .exclude(reviewee_attempt__student=request.user)
        )
        return Response([
            {
                "review_id": r.id,
                "assessment_id": r.assessment_id,
                "assessment_title": r.assessment.title,
                "status": r.status,
                "submitted": r.status == "submitted",
                "my_score": r.score,
            }
            for r in reviews
        ])

    @action(detail=False, methods=["get"])
    def received(self, request):
        """Submitted reviews of the requesting student's own attempts.

        Anonymized in the other direction from ``payload``: the reviewee
        sees the score, rubric scores and comments, never who reviewed
        them. Only submitted reviews are exposed — a pending assignment
        would leak that a review is coming (and from how many peers).
        Optional ``?assessment=<id>`` scopes to one assessment.
        """
        # Not get_queryset(): that scopes students to reviews they are
        # assigned to write, which is exactly the wrong direction here.
        reviews = (
            PeerReview.objects.select_related("assessment")
            .filter(
                reviewee_attempt__student=request.user,
                status="submitted",
            )
            .order_by("assessment_id", "submitted_at", "id")
        )
        assessment_id = request.query_params.get("assessment")
        if assessment_id:
            reviews = reviews.filter(assessment_id=assessment_id)
        return Response([
            {
                "review_id": r.id,
                "assessment_id": r.assessment_id,
                "assessment_title": r.assessment.title,
                "attempt_id": r.reviewee_attempt_id,
                "score": str(r.score) if r.score is not None else None,
                "rubric_scores": r.rubric_scores or {},
                "comments": r.comments,
                "submitted_at": r.submitted_at,
            }
            for r in reviews
        ])

    @action(detail=True, methods=["get"])
    def payload(self, request, pk=None):
        review = self.get_object()
        if review.reviewer_id != request.user.id:
            return Response(
                {"detail": "This review is not assigned to you."},
                status=status.HTTP_403_FORBIDDEN,
            )
        return Response(peer_review_service.review_payload(review))

    @action(detail=True, methods=["post"])
    def submit(self, request, pk=None):
        review = self.get_object()
        try:
            review = peer_review_service.submit_review(
                review=review,
                reviewer=request.user,
                score=request.data.get("score"),
                rubric_scores=request.data.get("rubric_scores"),
                comments=request.data.get("comments", ""),
            )
        except PermissionError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_403_FORBIDDEN)
        except ValidationError as exc:
            return Response(
                {"detail": exc.messages}, status=status.HTTP_400_BAD_REQUEST,
            )
        return Response({"id": review.id, "status": review.status})
