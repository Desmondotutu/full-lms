"""
Peer review service (Blackboard parity row #32).

- distribute: assign each submitted attempt to N distinct reviewers
  (never their own attempt), round-robin over active enrolled students
  who submitted.
- submit_review: reviewer scores/comments; enforces ownership, pending
  state, and self-review ban.
- review_payload: anonymized view of the attempt for the reviewer.
"""

import contextlib
from typing import TYPE_CHECKING

from django.core.exceptions import ValidationError

if TYPE_CHECKING:
    from assessment.models.peer_review import PeerReview
from django.db import transaction
from django.utils import timezone

from core_platform.audit import AuditLogger


def _is_assessment_staff(user, assessment) -> bool:
    if not user or not user.is_authenticated:
        return False
    if user.role == "institution_admin":
        return True
    offering = assessment.course_offering
    if user.id == offering.instructor_id:
        return True
    from academic.models.teaching import TeachingAssignment

    return TeachingAssignment.objects.filter(
        offering=offering,
        user=user,
    ).exists()


@transaction.atomic
def distribute(*, assessment, actor) -> list:
    """
    Create PeerReview rows for every submitted attempt: each attempt goes
    to `assessment.peer_review_count` distinct reviewers drawn from the
    other submitters. Idempotent-ish: skips assignments that already exist.
    """
    from assessment.models import AssessmentAttempt, PeerReview

    if not _is_assessment_staff(actor, assessment):
        raise PermissionError("Only assessment staff can distribute reviews.")

    if not assessment.peer_review_enabled:
        raise ValidationError("Peer review is not enabled on this assessment.")

    submissions = list(
        AssessmentAttempt.objects.filter(
            assessment=assessment,
            status="submitted",
        ).order_by("id")
    )
    reviewers = list(
        {s.student_id for s in submissions}
    )  # reviewers are the submitters (Blackboard behaviour)

    n = max(1, assessment.peer_review_count)
    created = []
    for offset, attempt in enumerate(submissions):
        # rotate the reviewer ring by offset so each attempt gets n distinct
        # reviewers, skipping its own author
        ring = reviewers[offset % len(reviewers) :] + reviewers[: offset % len(reviewers)]
        assigned = 0
        for reviewer_id in ring:
            if reviewer_id == attempt.student_id or assigned >= n:
                continue
            review, was_created = PeerReview.objects.get_or_create(
                assessment=assessment,
                reviewer_id=reviewer_id,
                reviewee_attempt=attempt,
            )
            if was_created:
                created.append(review)
            assigned += 1
    _audit(actor, "peerreview.distributed", assessment, {"created": len(created)})
    return created


@transaction.atomic
def submit_review(
    *, review: "PeerReview", reviewer, score=None, rubric_scores=None, comments=""
) -> "PeerReview":
    if review.reviewer_id != reviewer.id:
        raise PermissionError("This review is not assigned to you.")
    if review.status == "submitted":
        raise ValidationError("This review was already submitted.")
    if score is None and not rubric_scores:
        raise ValidationError("A score or rubric scores are required.")

    review.status = "submitted"
    review.score = score
    review.rubric_scores = rubric_scores or {}
    review.comments = comments or ""
    review.submitted_at = timezone.now()
    review.save()
    _audit(reviewer, "peerreview.submitted", review, {"assessment_id": review.assessment_id})
    return review


def review_payload(review: "PeerReview") -> dict:
    """Anonymized attempt content for the reviewer.

    Two things are stripped, and both matter:

    * **Identity** — a peer reviewer does not learn who wrote the paper.
    * **The answer key** — the snapshot's option dictionaries carry
      ``is_correct`` flags, and a reviewer who can read them is not
      reviewing, they are reading the marking scheme. Redaction goes
      through the same helper the attempt serializer uses, so the two
      paths cannot drift apart (Sprint 27, mapping §15.1 rows #8/#9).
    """
    from assessment.api.assessment_serializers import redact_snapshot_data

    attempt = review.reviewee_attempt
    snapshot = getattr(attempt, "snapshot", None)
    sections = []
    if snapshot:
        sections = redact_snapshot_data(snapshot.assessment_data.get("sections", []))
    answers = list(
        attempt.answers.values(
            "question_version_id",
            "answer_data",
            "status",
        )
    )
    return {
        "review_id": review.id,
        "status": review.status,
        "due_context": assessment_title(review),
        "sections": sections,
        "answers": answers,
        "rubric_id": review.rubric_id,
        "submitted": review.status == "submitted",
        "my_score": review.score,
        "my_comments": review.comments,
    }


def assessment_title(review) -> str:
    return review.assessment.title


def _audit(actor, action, target, metadata):
    with contextlib.suppress(Exception):
        AuditLogger().log(
            actor=actor,
            action=action,
            target_type=target.__class__.__name__.lower(),
            target_id=target.id,
            metadata=metadata or {},
        )
