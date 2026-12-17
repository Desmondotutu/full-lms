"""
Integration tests: Course versioning workflow.

Covers:
- CourseVersion state machine transitions (draft → review → published → archived)
- Invalid transitions blocked
- Snapshot storage at version creation
- Version numbering and ordering
- Actor tracking (created_by, reviewed_by)
"""

import pytest
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError

from academic.models import (
    Course,
    CourseVersion,
    Department,
    Institution,
)

User = get_user_model()


# ── Fixtures ────────────────────────────────────────────────────────────────


@pytest.fixture
def institution(db):
    return Institution.objects.create(name="Test University", short_name="TU")


@pytest.fixture
def department(db, institution):
    return Department.objects.create(name="Computer Science", code="CS", institution=institution)


@pytest.fixture
def course(db, institution, department):
    return Course.objects.create(
        institution=institution,
        department=department,
        code="CS101",
        title="Introduction to Computer Science",
        credits=3,
        level="undergraduate",
    )


@pytest.fixture
def author(db):
    return User.objects.create(
        email="instructor@test.com",
        first_name="Prof",
        last_name="Author",
        role="instructor",
        is_active=True,
    )


@pytest.fixture
def reviewer(db):
    return User.objects.create(
        email="reviewer@test.com",
        first_name="Review",
        last_name="er",
        role="institution_admin",
        is_active=True,
    )


@pytest.fixture
def version_draft(db, course, author):
    """Create a version in draft state with course snapshot."""
    return CourseVersion.objects.create(
        course=course,
        version_number=1,
        state="draft",
        created_by=author,
        snapshot={
            "title": course.title,
            "code": course.code,
            "modules": [],
            "description": "Initial draft",
        },
    )


# ── State Machine Tests ────────────────────────────────────────────────────


class TestStateMachineTransitions:
    """CourseVersion state machine: valid and invalid transitions."""

    def test_draft_to_review(self, version_draft, author):
        """Draft can be submitted for review."""
        version_draft.transition("review", actor=author, notes="Ready for review")
        version_draft.refresh_from_db()
        assert version_draft.state == "review"
        assert version_draft.reviewed_by == author
        assert version_draft.review_notes == "Ready for review"

    def test_review_to_published(self, version_draft, author, reviewer):
        """Review → published transition is valid."""
        version_draft.transition("review", actor=author)
        version_draft.transition("published", actor=reviewer)
        version_draft.refresh_from_db()
        assert version_draft.state == "published"
        assert version_draft.published_at is not None

    def test_review_back_to_draft(self, version_draft, author):
        """Review → draft is valid (send back for revision)."""
        version_draft.transition("review", actor=author)
        version_draft.transition("draft", actor=author)
        version_draft.refresh_from_db()
        assert version_draft.state == "draft"

    def test_published_to_archived(self, version_draft, author, reviewer):
        """Published → archived transition is valid."""
        version_draft.transition("review", actor=author)
        version_draft.transition("published", actor=reviewer)
        version_draft.transition("archived", actor=reviewer)
        version_draft.refresh_from_db()
        assert version_draft.state == "archived"
        assert version_draft.archived_at is not None

    def test_archived_is_terminal(self, version_draft, author, reviewer):
        """Archived state has no valid transitions."""
        version_draft.transition("review", actor=author)
        version_draft.transition("published", actor=reviewer)
        version_draft.transition("archived", actor=reviewer)
        with pytest.raises(ValidationError, match="Cannot transition"):
            version_draft.transition("draft", actor=author)


class TestInvalidTransitions:
    """Transitions that should be rejected by the state machine."""

    def test_draft_to_published_directly(self, version_draft, author):
        """Cannot jump from draft directly to published (must go through review)."""
        with pytest.raises(ValidationError, match="Cannot transition"):
            version_draft.transition("published", actor=author)

    def test_draft_to_archived_directly(self, version_draft, author):
        """Cannot jump from draft directly to archived."""
        with pytest.raises(ValidationError, match="Cannot transition"):
            version_draft.transition("archived", actor=author)

    def test_review_to_archived_directly(self, version_draft, author):
        """Cannot jump from review directly to archived (must publish first)."""
        version_draft.transition("review", actor=author)
        with pytest.raises(ValidationError, match="Cannot transition"):
            version_draft.transition("archived", actor=author)

    def test_published_to_draft(self, version_draft, author, reviewer):
        """Cannot move published back to draft (must use correction, not reversion)."""
        version_draft.transition("review", actor=author)
        version_draft.transition("published", actor=reviewer)
        with pytest.raises(ValidationError, match="Cannot transition"):
            version_draft.transition("draft", actor=author)

    def test_published_to_review(self, version_draft, author, reviewer):
        """Cannot move published back to review."""
        version_draft.transition("review", actor=author)
        version_draft.transition("published", actor=reviewer)
        with pytest.raises(ValidationError, match="Cannot transition"):
            version_draft.transition("review", actor=author)


# ── Versioning Tests ───────────────────────────────────────────────────────


class TestVersioning:
    """Course version numbering and ordering."""

    def test_multiple_versions_per_course(self, course, author):
        """A course can have multiple versions."""
        CourseVersion.objects.create(
            course=course,
            version_number=1,
            state="draft",
            created_by=author,
            snapshot={"version": 1},
        )
        CourseVersion.objects.create(
            course=course,
            version_number=2,
            state="draft",
            created_by=author,
            snapshot={"version": 2},
        )
        assert CourseVersion.objects.filter(course=course).count() == 2

    def test_unique_version_number_per_course(self, course, author):
        """Version numbers must be unique per course."""
        CourseVersion.objects.create(
            course=course,
            version_number=1,
            state="draft",
            created_by=author,
            snapshot={},
        )
        with pytest.raises(Exception):  # IntegrityError
            CourseVersion.objects.create(
                course=course,
                version_number=1,
                state="draft",
                created_by=author,
                snapshot={},
            )

    def test_versions_ordered_descending(self, course, author):
        """Versions are ordered newest-first by default."""
        CourseVersion.objects.create(
            course=course,
            version_number=2,
            state="draft",
            created_by=author,
            snapshot={},
        )
        CourseVersion.objects.create(
            course=course,
            version_number=1,
            state="archived",
            created_by=author,
            snapshot={},
        )
        versions = CourseVersion.objects.filter(course=course)
        assert versions[0].version_number == 2
        assert versions[1].version_number == 1

    def test_created_by_tracked(self, version_draft, author):
        """The creating user is recorded."""
        assert version_draft.created_by == author

    def test_reviewed_by_tracked_on_review(self, version_draft, author, reviewer):
        """The reviewing user is recorded on transition to review."""
        version_draft.transition("review", actor=reviewer, notes="Looks good")
        version_draft.refresh_from_db()
        assert version_draft.reviewed_by == reviewer


# ── Snapshot Tests ──────────────────────────────────────────────────────────


class TestSnapshots:
    """Course snapshot data stored at version creation."""

    def test_snapshot_stores_course_structure(self, course, author):
        """Snapshot captures the course structure at version time."""
        snapshot_data = {
            "title": "Introduction to CS",
            "code": "CS101",
            "modules": [
                {"title": "Week 1: Variables", "content_items": []},
                {"title": "Week 2: Loops", "content_items": []},
            ],
            "learning_objectives": "Understand basic programming",
        }
        version = CourseVersion.objects.create(
            course=course,
            version_number=1,
            state="draft",
            created_by=author,
            snapshot=snapshot_data,
        )
        assert version.snapshot == snapshot_data
        assert version.snapshot["modules"][0]["title"] == "Week 1: Variables"

    def test_snapshot_defaults_to_empty_dict(self, course, author):
        """If no snapshot provided, defaults to empty dict."""
        version = CourseVersion.objects.create(
            course=course,
            version_number=1,
            state="draft",
            created_by=author,
        )
        assert version.snapshot == {}

    def test_snapshot_preserved_through_transitions(self, version_draft, author, reviewer):
        """Snapshot data is preserved across state transitions."""
        original_snapshot = version_draft.snapshot.copy()
        version_draft.transition("review", actor=author)
        version_draft.transition("published", actor=reviewer)
        version_draft.refresh_from_db()
        assert version_draft.snapshot == original_snapshot
