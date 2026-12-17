"""
§15.1 permission-based cross-course messaging.

A conversation may be *shared* into additional course offerings. The
permission model under test (``collaboration.conversations``):

* only discussions and wikis are shareable — a journal's privacy is
  offering-scoped, and a blog's authorship is too;
* creating a cross-course conversation requires teaching authority in the
  home offering *and* every shared one (a student can never do it, an
  instructor of only the home course cannot pull in a course they do not
  teach);
* membership in any shared offering grants read AND post access — that is
  the point of the feature;
* staff of a shared offering may moderate it, and a mention may reach them;
* ``visible_conversations`` lists a shared conversation for members of the
  shared offering, not only of the home offering.
"""

import uuid

import pytest
from django.core.exceptions import ValidationError
from rest_framework.test import APIClient

from collaboration import conversations as svc
from collaboration.models import Conversation

pytestmark = pytest.mark.django_db

TEST_DOMAIN = "test.localhost"

CONVERSATIONS_URL = "/api/collaboration/conversations/"


@pytest.fixture
def second_offering(course, term, instructor):
    """A second offering taught by the same instructor (their other course)."""
    from academic.models.course import Course, CourseOffering

    other_course = Course.objects.create(
        code=f"XCRS{uuid.uuid4().hex[:4].upper()}",
        title="Cross-Flight Radiotelephony",
        institution=course.institution,
        credits=5,
    )
    return CourseOffering.objects.create(
        course=other_course,
        term=term,
        section="A",
        instructor=instructor,
        status="published",
    )


@pytest.fixture
def shared_student(student, second_offering):
    """A student enrolled in the *shared* offering but not the home one."""
    from academic.models.enrollment import Enrollment

    return Enrollment.objects.create(
        student=student,
        course_offering=second_offering,
        status="active",
    ).student


def _cross_course_discussion(actor, home, shared):
    return svc.create_conversation(
        actor=actor,
        kind=Conversation.Kind.DISCUSSION,
        title="Joint ground-school thread",
        course_offering=home,
        shared_offering_ids=[shared.pk],
    )


# ── Creation authority ───────────────────────────────────────────────────────


class TestCrossCourseCreation:
    def test_instructor_of_both_courses_may_share(
        self,
        instructor,
        offering,
        second_offering,
    ):
        conversation = _cross_course_discussion(
            instructor,
            offering,
            second_offering,
        )
        assert set(svc.shared_offering_ids(conversation)) == {second_offering.pk}

    def test_student_may_not_create_a_cross_course_thread(
        self,
        student,
        enrolled,
        offering,
        second_offering,
    ):
        with pytest.raises(ValidationError):
            _cross_course_discussion(student, offering, second_offering)

    def test_instructor_without_authority_in_the_shared_course_refused(
        self,
        instructor,
        offering,
        second_offering,
    ):
        """The instructor teaches the home offering but not the shared one."""
        from academic.models.course import CourseOffering

        stranger = CourseOffering.objects.create(
            course=second_offering.course,
            term=second_offering.term,
            section="B",
            instructor=None,
            status="published",
        )
        with pytest.raises(ValidationError):
            _cross_course_discussion(instructor, offering, stranger)

    def test_a_journal_is_never_shared(
        self,
        instructor,
        offering,
        second_offering,
    ):
        with pytest.raises(ValidationError):
            svc.create_conversation(
                actor=instructor,
                kind=Conversation.Kind.JOURNAL,
                title="My log",
                course_offering=offering,
                shared_offering_ids=[second_offering.pk],
            )

    def test_a_blog_is_never_shared(
        self,
        instructor,
        offering,
        second_offering,
    ):
        with pytest.raises(ValidationError):
            svc.create_conversation(
                actor=instructor,
                kind=Conversation.Kind.BLOG,
                title="Course notes",
                course_offering=offering,
                shared_offering_ids=[second_offering.pk],
            )


# ── Read / post / moderate across the share ──────────────────────────────────


class TestCrossCourseAccess:
    def test_member_of_shared_offering_reads_and_posts(
        self,
        instructor,
        offering,
        second_offering,
        shared_student,
    ):
        conversation = _cross_course_discussion(
            instructor,
            offering,
            second_offering,
        )
        assert svc.can_read(shared_student, conversation)
        assert svc.can_post(shared_student, conversation)
        post = svc.create_post(
            conversation=conversation,
            author=shared_student,
            body="Joining from the radio course.",
        )
        assert post.pk

    def test_non_member_of_either_course_cannot_read(
        self,
        instructor,
        offering,
        second_offering,
        other_student,
    ):
        conversation = _cross_course_discussion(
            instructor,
            offering,
            second_offering,
        )
        assert not svc.can_read(other_student, conversation)
        assert not svc.can_post(other_student, conversation)

    def test_home_course_member_reads_a_shared_thread(
        self,
        instructor,
        offering,
        second_offering,
        enrolled,
        student,
    ):
        conversation = _cross_course_discussion(
            instructor,
            offering,
            second_offering,
        )
        assert svc.can_read(student, conversation)

    def test_staff_of_shared_offering_may_moderate(
        self,
        offering,
        second_offering,
        shared_student,
        instructor,
    ):
        from academic.models.teaching import TeachingAssignment

        # A *different* instructor teaches only the shared offering.
        co_instructor = type(instructor).objects.create_user(
            email=f"coinstr_{uuid.uuid4().hex[:8]}@aviatolms.com",
            password="AviationTest123!",
            first_name="Co",
            last_name="Teacher",
            role="instructor",
            is_active=True,
        )
        TeachingAssignment.objects.create(
            offering=second_offering,
            user=co_instructor,
            role="instructor",
        )
        conversation = _cross_course_discussion(
            instructor,
            offering,
            second_offering,
        )
        post = svc.create_post(
            conversation=conversation,
            author=shared_student,
            body="hello",
        )
        assert svc.can_moderate(co_instructor, conversation)
        deleted = svc.delete_post(post=post, actor=co_instructor)
        assert deleted.is_deleted

    def test_mention_reaches_staff_of_the_shared_offering(
        self,
        instructor,
        offering,
        second_offering,
    ):
        from academic.models.teaching import TeachingAssignment

        co_instructor = type(instructor).objects.create_user(
            email=f"mention_{uuid.uuid4().hex[:8]}@aviatolms.com",
            password="AviationTest123!",
            first_name="Mention",
            last_name="Co",
            role="instructor",
            is_active=True,
        )
        TeachingAssignment.objects.create(
            offering=second_offering,
            user=co_instructor,
            role="instructor",
        )
        conversation = _cross_course_discussion(
            instructor,
            offering,
            second_offering,
        )
        audience = svc.audience_ids_for(conversation)
        assert co_instructor.pk in audience
        local_part = co_instructor.email.split("@")[0]
        resolved = svc.resolve_mentions(
            f"ping @{local_part} please review",
            audience,
        )
        assert [u.pk for u, _ in resolved] == [co_instructor.pk]


# ── Visibility listing ───────────────────────────────────────────────────────


class TestCrossCourseVisibility:
    def test_shared_conversation_lists_for_shared_offering_member(
        self,
        instructor,
        offering,
        second_offering,
        shared_student,
    ):
        conversation = _cross_course_discussion(
            instructor,
            offering,
            second_offering,
        )
        assert conversation in svc.visible_conversations(shared_student)

    def test_shared_conversation_lists_for_home_offering_member(
        self,
        instructor,
        offering,
        second_offering,
        enrolled,
        student,
    ):
        conversation = _cross_course_discussion(
            instructor,
            offering,
            second_offering,
        )
        assert conversation in svc.visible_conversations(student)

    def test_shared_conversation_absent_for_outsider(
        self,
        instructor,
        offering,
        second_offering,
        other_student,
    ):
        conversation = _cross_course_discussion(
            instructor,
            offering,
            second_offering,
        )
        assert conversation not in svc.visible_conversations(other_student)


# ── API surface ──────────────────────────────────────────────────────────────


class TestCrossCourseAPI:
    @pytest.fixture(autouse=True)
    def _suite_on(self, enable_flags):
        enable_flags(conversations=True)

    def _client(self, user):
        c = APIClient(SERVER_NAME=TEST_DOMAIN)
        c.force_authenticate(user)
        return c

    def test_create_and_read_through_the_api(
        self,
        instructor,
        offering,
        second_offering,
        shared_student,
    ):
        c = self._client(instructor)
        response = c.post(
            CONVERSATIONS_URL,
            {
                "kind": "discussion",
                "title": "Joint thread",
                "course_offering": offering.pk,
                "shared_offering_ids": [second_offering.pk],
            },
            format="json",
        )
        assert response.status_code == 201, response.content
        pk = response.data["id"]

        # The student in the shared offering can read and post to it.
        other = self._client(shared_student)
        assert other.get(CONVERSATIONS_URL).status_code == 200
        listed = other.get(CONVERSATIONS_URL)
        rows = listed.data["results"] if isinstance(listed.data, dict) else listed.data
        assert pk in [row["id"] for row in rows]

        post_response = other.post(
            f"{CONVERSATIONS_URL}{pk}/posts/",
            {"body": "Hello from B section."},
            format="json",
        )
        assert post_response.status_code == 201, post_response.content

    def test_student_cannot_create_one_through_the_api(
        self,
        student,
        enrolled,
        offering,
        second_offering,
    ):
        c = self._client(student)
        response = c.post(
            CONVERSATIONS_URL,
            {
                "kind": "discussion",
                "title": "Sneaky cross-course",
                "course_offering": offering.pk,
                "shared_offering_ids": [second_offering.pk],
            },
            format="json",
        )
        assert response.status_code == 403, response.content

    def test_journal_share_refused_through_the_api(
        self,
        instructor,
        offering,
        second_offering,
    ):
        c = self._client(instructor)
        response = c.post(
            CONVERSATIONS_URL,
            {
                "kind": "journal",
                "title": "Shared journal",
                "course_offering": offering.pk,
                "shared_offering_ids": [second_offering.pk],
            },
            format="json",
        )
        assert response.status_code in (400, 403), response.content
