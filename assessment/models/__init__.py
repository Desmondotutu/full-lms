"""
Assessment Engine models — Phase 3.

Covers:
  TG-3.1: Question Bank (versioned questions, categories, types)
  TG-3.2: Assessment Delivery (config, attempts, autosave, timing)
  TG-3.3: Scoring, Marking, Appeals (objective scoring, manual marking, moderation)
"""
from .question_bank import (
    QuestionCategory,
    Question,
    QuestionVersion,
    QuestionMedia,
)
from .assessment_config import (
    Assessment,
    AssessmentSection,
    AssessmentSectionQuestion,
    AssessmentAccommodation,
)
from .attempt import (
    AssessmentAttempt,
    AttemptSnapshot,
    AttemptAnswer,
    AttemptAutosave,
    SubmissionReceipt,
)
from .scoring import (
    ObjectiveAnswerKey,
    Rubric,
    RubricCriterion,
    ManualMarking,
    ManualMarkingQueue,
    ModerationAction,
    GradeAppeal,
)
from .exceptions import AssessmentException
from .peer_review import PeerReview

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
