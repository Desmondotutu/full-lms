"""
Assessment Engine models — Phase 3.

Covers:
  TG-3.1: Question Bank (versioned questions, categories, types)
  TG-3.2: Assessment Delivery (config, attempts, autosave, timing)
  TG-3.3: Scoring, Marking, Appeals (objective scoring, manual marking, moderation)
"""

from .assessment_config import (
    Assessment,
    AssessmentAccommodation,
    AssessmentSection,
    AssessmentSectionQuestion,
)
from .attempt import (
    AssessmentAttempt,
    AttemptAnswer,
    AttemptAutosave,
    AttemptSnapshot,
    SubmissionReceipt,
)
from .exceptions import AssessmentException
from .peer_review import PeerReview
from .question_bank import (
    Question,
    QuestionCategory,
    QuestionMedia,
    QuestionVersion,
)
from .scoring import (
    GradeAppeal,
    ManualMarking,
    ManualMarkingQueue,
    ModerationAction,
    ObjectiveAnswerKey,
    Rubric,
    RubricCriterion,
)

__all__ = [
    # TG-3.1: Question Bank
    "QuestionCategory",
    "Question",
    "QuestionVersion",
    "QuestionMedia",
    # TG-3.2: Assessment Delivery
    "Assessment",
    "AssessmentSection",
    "AssessmentSectionQuestion",
    "AssessmentAccommodation",
    "AssessmentAttempt",
    "AttemptSnapshot",
    "AttemptAnswer",
    "AttemptAutosave",
    "SubmissionReceipt",
    # TG-3.3: Scoring
    "ObjectiveAnswerKey",
    "Rubric",
    "RubricCriterion",
    "ManualMarking",
    "ManualMarkingQueue",
    "ModerationAction",
    "GradeAppeal",
    # Phase B: per-student exceptions
    "AssessmentException",
    # Phase D: peer review
    "PeerReview",
]
