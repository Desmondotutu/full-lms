"""
Assessment Engine API routes — Phase 3.

TG-3.1: Question bank categories, questions, versions, media, answer keys
TG-3.2: Assessments, assessment-sections, accommodations, attempts, answers, autosave, receipts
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
from .question_engine_views import (
    QuestionAnswerViewSet,
    QuestionAttemptViewSet,
    QuestionBankEntryViewSet,
    QuestionHintViewSet,
    QuestionReferenceViewSet,
    QuestionSetReferenceViewSet,
    QuestionUsageViewSet,
)
from .question_views import (
    QuestionCategoryViewSet,
    QuestionMediaViewSet,
    QuestionVersionViewSet,
    QuestionViewSet,
)
from .quiz_engine_views import (
    AssessmentAccessRuleViewSet,
    AssessmentAttemptSlotViewSet,
    AssessmentFeedbackBandViewSet,
    AssessmentOverrideViewSet,
    AssessmentSlotViewSet,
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

# Phase 1: Question bank entries and question engine
router.register(r"question-bank-entries", QuestionBankEntryViewSet, basename="question-bank-entry")
router.register(r"question-answers", QuestionAnswerViewSet, basename="question-answer")
router.register(r"question-hints", QuestionHintViewSet, basename="question-hint")
router.register(r"question-references", QuestionReferenceViewSet, basename="question-reference")
router.register(r"question-set-references", QuestionSetReferenceViewSet, basename="question-set-reference")
router.register(r"question-usages", QuestionUsageViewSet, basename="question-usage")
router.register(r"question-attempts", QuestionAttemptViewSet, basename="question-attempt")

# Phase 2: Quiz delivery configuration
router.register(r"assessment-slots", AssessmentSlotViewSet, basename="assessment-slot")
router.register(r"assessment-feedback-bands", AssessmentFeedbackBandViewSet, basename="assessment-feedback-band")
router.register(r"assessment-overrides", AssessmentOverrideViewSet, basename="assessment-override")
router.register(r"assessment-access-rules", AssessmentAccessRuleViewSet, basename="assessment-access-rule")
router.register(r"assessment-attempt-slots", AssessmentAttemptSlotViewSet, basename="assessment-attempt-slot")

# TG-3.2: Assessment Delivery
router.register(r"assessments", AssessmentViewSet, basename="assessment")
# assessment-sections/, not sections/: plain "sections" collided with the
# academic app's CourseSectionViewSet at the API root and was shadowed by
# it (academic is included first in flexicash.urls), so assessment-section
# list/detail/CRUD were unreachable. This prefix also matches the existing
# assessment-sections/<id>/pages/ route in flexicash.urls.
router.register(r"assessment-sections", AssessmentSectionViewSet, basename="assessment-section")
router.register(r"accommodations", AssessmentAccommodationViewSet, basename="accommodation")
router.register(r"attempts", AssessmentAttemptViewSet, basename="attempt")
router.register(r"answers", AttemptAnswerViewSet, basename="attempt-answer")
router.register(r"receipts", SubmissionReceiptViewSet, basename="submission-receipt")

# Phase B: per-student exceptions (Blackboard row #61)
router.register(r"assessment-exceptions", AssessmentExceptionViewSet, basename="assessment-exception")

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
