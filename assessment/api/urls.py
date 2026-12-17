"""
Assessment Engine API routes — Phase 3.

TG-3.1: Question bank categories, questions, versions, media, answer keys
TG-3.2: Assessments, sections, accommodations, attempts, answers, autosave, receipts
TG-3.3: Rubrics, manual marking, marking queues, moderation, grade appeals
§5.1/§5.2: per-assessment result print/export (PDF, JSON)
"""

from django.urls import path
from rest_framework.routers import DefaultRouter

from .assessment_result_views import (
    AssessmentResultSelfView,
    AssessmentResultStudentView,
)
from .assessment_views import (
    AssessmentAccommodationViewSet,
    AssessmentAttemptViewSet,
    AssessmentSectionViewSet,
    AssessmentViewSet,
    AttemptAnswerViewSet,
    SubmissionReceiptViewSet,
)
from .exception_views import AssessmentExceptionViewSet
from .peer_review_views import PeerReviewViewSet
from .question_views import (
    QuestionCategoryViewSet,
    QuestionMediaViewSet,
    QuestionVersionViewSet,
    QuestionViewSet,
)
from .scoring_views import (
    GradeAppealViewSet,
    ManualMarkingQueueViewSet,
    ManualMarkingViewSet,
    ModerationActionViewSet,
    ObjectiveAnswerKeyViewSet,
    RubricCriterionViewSet,
    RubricViewSet,
)

router = DefaultRouter()

# TG-3.1: Question Bank
router.register(r"question-categories", QuestionCategoryViewSet, basename="question-category")
router.register(r"questions", QuestionViewSet, basename="question")
router.register(r"question-versions", QuestionVersionViewSet, basename="question-version")
router.register(r"question-media", QuestionMediaViewSet, basename="question-media")

# TG-3.2: Assessment Delivery
router.register(r"assessments", AssessmentViewSet, basename="assessment")
router.register(r"sections", AssessmentSectionViewSet, basename="assessment-section")
router.register(r"accommodations", AssessmentAccommodationViewSet, basename="accommodation")
router.register(r"attempts", AssessmentAttemptViewSet, basename="attempt")
router.register(r"answers", AttemptAnswerViewSet, basename="attempt-answer")
router.register(r"receipts", SubmissionReceiptViewSet, basename="submission-receipt")

# Phase B: per-student exceptions (Blackboard row #61)
router.register(
    r"assessment-exceptions", AssessmentExceptionViewSet, basename="assessment-exception"
)

# Phase D: peer review (row #32)
router.register(r"peer-reviews", PeerReviewViewSet, basename="peer-review")

# TG-3.3: Scoring & Marking
router.register(r"answer-keys", ObjectiveAnswerKeyViewSet, basename="answer-key")
router.register(r"rubrics", RubricViewSet, basename="rubric")
router.register(r"criteria", RubricCriterionViewSet, basename="rubric-criterion")
router.register(r"manual-markings", ManualMarkingViewSet, basename="manual-marking")
router.register(r"marking-queues", ManualMarkingQueueViewSet, basename="marking-queue")
router.register(r"moderation-actions", ModerationActionViewSet, basename="moderation-action")
router.register(r"grade-appeals", GradeAppealViewSet, basename="grade-appeal")

urlpatterns = list(router.urls)

# §5.1 / §5.2 per-assessment result print/export. Explicit paths
# (not router actions) so the URLs read /result/ and /result/{id}/
# rather than a nested action suffix, and so ?format=pdf reaches the
# view's own renderer instead of DRF content negotiation.
urlpatterns += [
    path(
        "assessments/<int:assessment_id>/result/",
        AssessmentResultSelfView.as_view(),
        name="assessment-result-self",
    ),
    path(
        "assessments/<int:assessment_id>/result/<int:student_id>/",
        AssessmentResultStudentView.as_view(),
        name="assessment-result-student",
    ),
]
