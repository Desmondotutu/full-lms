"""
P1 item 10 — graded discussions/journals (audit E8/E9/F7/F8).

The rules under test: points make a discussion/journal graded (null =
ungraded, as before); only teaching staff set points or grade; the
first grade creates the gradebook column and every grade writes a
ScoreEntry, so the mark flows into gradebook totals/report; a student
only ever sees their own grade/feedback; journal privacy (author +
staff) is preserved, and a group journal widens reading/posting to the
group's members while grades stay per-member.
"""

from decimal import Decimal

import pytest
from django.core.exceptions import ValidationError
from rest_framework.test import APIClient

from collaboration import conversations as svc
from collaboration.models import Conversation, ConversationGrade

pytestmark = pytest.mark.django_db

API = "/api/collaboration"
TEST_DOMAIN = "test.localhost"


def _enroll(user, offering, status="active"):
    from academic.models.enrollment import Enrollment

    return Enrollment.objects.create(
        student=user, course_offering=offering, status=status,
    )


def _graded_discussion(instructor, offering, **kw):
    return svc.create_conversation(
        actor=instructor, kind=Conversation.Kind.DISCUSSION,
        title=kw.pop("title", "Week 1 discussion"),
        course_offering=offering,
        points_possible=kw.pop("points_possible", 20),
        grade_weight=kw.pop("grade_weight", 10),
        **kw,
    )


def _group_with(offering, enrollments, name="Alpha"):
    from academic.models.course_groups import CourseGroup, GroupMembership, GroupSet

    group_set = GroupSet.objects.create(offering=offering, name=f"{name} set")
    group = CourseGroup.objects.create(group_set=group_set, name=name)
    for enrollment in enrollments:
        GroupMembership.objects.create(group=group, enrollment=enrollment)
    return group


def _client(user):
    client = APIClient(SERVER_NAME=TEST_DOMAIN)
    client.force_authenticate(user)
    return client


# ── Creation rules ──────────────────────────────────────────────────────────

class TestGradedCreation:
    def test_staff_creates_a_graded_discussion(self, instructor, offering):
        conversation = _graded_discussion(instructor, offering)
        assert conversation.is_graded
        assert conversation.points_possible == Decimal("20")
        assert conversation.grade_weight == Decimal("10")
        # The gradebook column is created on the first grade, not now.
        assert conversation.grade_component_id is None

    def test_weight_defaults_to_points(self, instructor, offering):
        conversation = svc.create_conversation(
            actor=instructor, kind=Conversation.Kind.DISCUSSION,
            title="Default weight", course_offering=offering,
            points_possible=15,
        )
        assert conversation.grade_weight == Decimal("15")

    def test_ungraded_is_still_the_default(self, student, enrolled, offering):
        conversation = svc.create_conversation(
            actor=student, kind=Conversation.Kind.DISCUSSION,
            title="Plain thread", course_offering=offering,
        )
        assert not conversation.is_graded
        assert conversation.points_possible is None

    def test_a_student_cannot_create_a_graded_conversation(
        self, student, enrolled, offering,
    ):
        with pytest.raises(ValidationError):
            svc.create_conversation(
                actor=student, kind=Conversation.Kind.DISCUSSION,
                title="Grade me", course_offering=offering,
                points_possible=20,
            )
        with pytest.raises(ValidationError):
            svc.create_conversation(
                actor=student, kind=Conversation.Kind.JOURNAL,
                title="My graded log", course_offering=offering,
                points_possible=20,
            )

    def test_blogs_and_wikis_cannot_be_graded(self, instructor, offering):
        for kind in (Conversation.Kind.BLOG, Conversation.Kind.WIKI):
            with pytest.raises(ValidationError):
                svc.create_conversation(
                    actor=instructor, kind=kind, title="Nope",
                    course_offering=offering, points_possible=10,
                )

    def test_points_must_be_positive(self, instructor, offering):
        with pytest.raises(ValidationError):
            _graded_discussion(instructor, offering, points_possible=0)

    def test_a_graded_conversation_cannot_be_shared_or_tenant_wide(
        self, instructor, offering, institution_admin,
    ):
        with pytest.raises(ValidationError):
            svc.create_conversation(
                actor=instructor, kind=Conversation.Kind.DISCUSSION,
                title="Shared", course_offering=offering,
                points_possible=10, shared_offering_ids=[offering.pk + 999],
            )
        with pytest.raises(ValidationError):
            svc.create_conversation(
                actor=institution_admin, kind=Conversation.Kind.DISCUSSION,
                title="Tenant", tenant_wide=True, points_possible=10,
            )

    def test_a_staff_graded_journal_needs_an_owner_or_group(
        self, instructor, offering,
    ):
        with pytest.raises(ValidationError):
            svc.create_conversation(
                actor=instructor, kind=Conversation.Kind.JOURNAL,
                title="Nobody's journal", course_offering=offering,
                points_possible=10,
            )


# ── Grading flow into the gradebook ─────────────────────────────────────────

class TestGradingFlow:
    def test_first_grade_creates_component_and_entry(
        self, instructor, student, enrolled, offering,
    ):
        from academic.models.gradebook import AssessmentComponent, ScoreEntry

        conversation = _graded_discussion(instructor, offering)
        svc.create_post(conversation=conversation, author=student,
                        body="My contribution")
        grade = svc.grade_participant(
            conversation=conversation, actor=instructor, student=student,
            score=16, feedback="Strong opening post.",
        )
        conversation.refresh_from_db()
        component = conversation.grade_component
        assert component is not None
        assert component.course_offering_id == offering.pk
        assert component.max_score == Decimal("20")
        assert component.weight == Decimal("10")
        assert component.name == "Week 1 discussion"

        entry = ScoreEntry.objects.get(student=student, component=component)
        assert entry.earned_score == Decimal("16")
        assert entry.status == "graded"
        assert entry.graded_by_id == instructor.pk
        # Feedback is not gradebook-visible notes.
        assert "Strong opening" not in entry.notes
        assert grade.score_entry_id == entry.pk
        assert grade.feedback == "Strong opening post."
        assert AssessmentComponent.objects.filter(
            course_offering=offering).count() == 1

    def test_grade_flows_into_gradebook_totals_and_report(
        self, instructor, student, enrolled, offering,
    ):
        from academic.services import gradebook_service

        conversation = _graded_discussion(instructor, offering)
        svc.grade_participant(
            conversation=conversation, actor=instructor, student=student,
            score=16, feedback="Good.",
        )
        result = gradebook_service.calculate_student(offering, student)
        # Only column: 16/20 = 80%.
        assert result["total"] == Decimal("80.00")
        names = [node["name"] for node in result["breakdown"]]
        assert "Week 1 discussion" in names

        report = gradebook_service.report_for_student(offering, student)
        assert report["total"] == Decimal("80.00")
        assert [n["name"] for n in report["breakdown"]] == ["Week 1 discussion"]

    def test_regrading_updates_instead_of_duplicating(
        self, instructor, student, enrolled, offering,
    ):
        from academic.models.gradebook import GradeHistory, ScoreEntry

        conversation = _graded_discussion(instructor, offering)
        svc.grade_participant(conversation=conversation, actor=instructor,
                              student=student, score=10)
        svc.grade_participant(conversation=conversation, actor=instructor,
                              student=student, score=18, feedback="Better.")
        conversation.refresh_from_db()
        entries = ScoreEntry.objects.filter(
            student=student, component=conversation.grade_component)
        assert entries.count() == 1
        assert entries.get().earned_score == Decimal("18")
        assert ConversationGrade.objects.filter(
            conversation=conversation, student=student).count() == 1
        assert GradeHistory.objects.filter(
            student=student, component=conversation.grade_component,
        ).count() == 2

    def test_score_out_of_range_is_refused(
        self, instructor, student, enrolled, offering,
    ):
        conversation = _graded_discussion(instructor, offering)
        with pytest.raises(ValidationError):
            svc.grade_participant(conversation=conversation, actor=instructor,
                                  student=student, score=21)
        with pytest.raises(ValidationError):
            svc.grade_participant(conversation=conversation, actor=instructor,
                                  student=student, score=-1)

    def test_only_staff_grade_and_only_enrolled_students_are_graded(
        self, instructor, student, other_student, enrolled, offering,
    ):
        conversation = _graded_discussion(instructor, offering)
        with pytest.raises(ValidationError):
            svc.grade_participant(conversation=conversation, actor=student,
                                  student=student, score=10)
        with pytest.raises(ValidationError):
            svc.grade_participant(conversation=conversation, actor=instructor,
                                  student=other_student, score=10)

    def test_an_ungraded_conversation_cannot_be_graded(
        self, instructor, student, enrolled, offering,
    ):
        conversation = svc.create_conversation(
            actor=instructor, kind=Conversation.Kind.DISCUSSION,
            title="Plain", course_offering=offering,
        )
        with pytest.raises(ValidationError):
            svc.grade_participant(conversation=conversation, actor=instructor,
                                  student=student, score=10)
        conversation.refresh_from_db()
        assert conversation.grade_component_id is None

    def test_clearing_a_grade_removes_the_entry_keeps_feedback(
        self, instructor, student, enrolled, offering,
    ):
        from academic.models.gradebook import ScoreEntry

        conversation = _graded_discussion(instructor, offering)
        svc.grade_participant(conversation=conversation, actor=instructor,
                              student=student, score=12, feedback="Draft.")
        grade = svc.grade_participant(
            conversation=conversation, actor=instructor, student=student,
            score=None, feedback="Repost, then I will grade.",
        )
        assert grade.score is None
        assert grade.feedback == "Repost, then I will grade."
        assert grade.score_entry_id is None
        conversation.refresh_from_db()
        assert not ScoreEntry.objects.filter(
            student=student, component=conversation.grade_component).exists()

    def test_a_locked_gradebook_entry_refuses_regrading(
        self, instructor, student, enrolled, offering,
    ):
        conversation = _graded_discussion(instructor, offering)
        svc.grade_participant(conversation=conversation, actor=instructor,
                              student=student, score=12)
        conversation.refresh_from_db()
        entry = conversation.grades.get(student=student).score_entry
        entry.is_locked = True
        entry.save(update_fields=["is_locked"])
        with pytest.raises(ValidationError):
            svc.grade_participant(conversation=conversation, actor=instructor,
                                  student=student, score=15)
        # The conversation grade did not diverge from the gradebook.
        assert conversation.grades.get(student=student).score == Decimal("12")

    def test_component_name_collision_does_not_hijack_a_manual_column(
        self, instructor, student, enrolled, offering,
    ):
        from academic.models.gradebook import AssessmentComponent

        manual = AssessmentComponent.objects.create(
            course_offering=offering, name="Week 1 discussion",
            max_score=100, weight=50,
        )
        conversation = _graded_discussion(instructor, offering)
        svc.grade_participant(conversation=conversation, actor=instructor,
                              student=student, score=10)
        conversation.refresh_from_db()
        assert conversation.grade_component_id != manual.pk
        assert conversation.grade_component.name.startswith("Week 1 discussion (")


# ── Configure points on an existing conversation ────────────────────────────

class TestConfigureGrading:
    def test_staff_makes_a_student_journal_graded(
        self, instructor, student, enrolled, offering,
    ):
        journal = svc.create_conversation(
            actor=student, kind=Conversation.Kind.JOURNAL,
            title="Flight log", course_offering=offering,
        )
        svc.configure_grading(conversation=journal, actor=instructor,
                              points_possible=10, grade_weight=5)
        journal.refresh_from_db()
        assert journal.is_graded
        grade = svc.grade_participant(
            conversation=journal, actor=instructor, student=student,
            score=9, feedback="Reflective.",
        )
        assert grade.score == Decimal("9")
        journal.refresh_from_db()
        assert journal.grade_component.max_score == Decimal("10")

    def test_a_student_cannot_configure_points(
        self, student, enrolled, offering,
    ):
        journal = svc.create_conversation(
            actor=student, kind=Conversation.Kind.JOURNAL,
            title="Flight log", course_offering=offering,
        )
        with pytest.raises(ValidationError):
            svc.configure_grading(conversation=journal, actor=student,
                                  points_possible=10)

    def test_changing_points_and_weight_updates_the_column(
        self, instructor, student, enrolled, offering,
    ):
        conversation = _graded_discussion(instructor, offering)
        svc.grade_participant(conversation=conversation, actor=instructor,
                              student=student, score=16)
        svc.configure_grading(conversation=conversation, actor=instructor,
                              points_possible=25, grade_weight=20)
        conversation.refresh_from_db()
        assert conversation.grade_component.max_score == Decimal("25")
        assert conversation.grade_component.weight == Decimal("20")

    def test_points_cannot_drop_below_a_grade_already_given(
        self, instructor, student, enrolled, offering,
    ):
        conversation = _graded_discussion(instructor, offering)
        svc.grade_participant(conversation=conversation, actor=instructor,
                              student=student, score=16)
        with pytest.raises(ValidationError):
            svc.configure_grading(conversation=conversation, actor=instructor,
                                  points_possible=10)

    def test_clearing_points_removes_column_keeps_grade_and_feedback(
        self, instructor, student, enrolled, offering,
    ):
        from academic.models.gradebook import AssessmentComponent, ScoreEntry
        from academic.services import gradebook_service

        conversation = _graded_discussion(instructor, offering)
        svc.grade_participant(conversation=conversation, actor=instructor,
                              student=student, score=16, feedback="Good.")
        component_id = conversation.grade_component_id
        svc.configure_grading(conversation=conversation, actor=instructor,
                              points_possible=None)
        conversation.refresh_from_db()
        assert not conversation.is_graded
        assert conversation.grade_component_id is None
        assert not AssessmentComponent.objects.filter(pk=component_id).exists()
        assert not ScoreEntry.objects.filter(student=student).exists()
        grade = conversation.grades.get(student=student)
        assert grade.score == Decimal("16")
        assert grade.feedback == "Good."
        assert grade.score_entry_id is None
        result = gradebook_service.calculate_student(offering, student)
        assert result["breakdown"] == []

        # Setting points again re-syncs the kept grade into a new column.
        svc.configure_grading(conversation=conversation, actor=instructor,
                              points_possible=20, grade_weight=10)
        conversation.refresh_from_db()
        assert conversation.grade_component_id is not None
        entry = ScoreEntry.objects.get(
            student=student, component=conversation.grade_component)
        assert entry.earned_score == Decimal("16")


# ── Journal privacy + individual graded journal ─────────────────────────────

class TestGradedJournalPrivacy:
    def test_staff_opens_a_graded_journal_for_one_student(
        self, instructor, student, other_student, enrolled, offering,
    ):
        _enroll(other_student, offering)
        journal = svc.create_conversation(
            actor=instructor, kind=Conversation.Kind.JOURNAL,
            title="Weekly reflection", course_offering=offering,
            points_possible=10, journal_owner=student,
        )
        assert journal.author_id == student.pk
        assert svc.can_read(student, journal)
        assert svc.can_post(student, journal)
        assert svc.can_read(instructor, journal)
        # Journal privacy preserved: a fellow student cannot read it.
        assert not svc.can_read(other_student, journal)
        listed = set(svc.visible_conversations(other_student)
                     .values_list("id", flat=True))
        assert journal.pk not in listed

        svc.grade_participant(conversation=journal, actor=instructor,
                              student=student, score=8)
        # Only the author can be graded in an individual journal.
        with pytest.raises(ValidationError):
            svc.grade_participant(conversation=journal, actor=instructor,
                                  student=other_student, score=8)


# ── Group journal ───────────────────────────────────────────────────────────

class TestGroupJournal:
    @pytest.fixture
    def group_journal(self, instructor, student, other_student, offering):
        enrolled = _enroll(student, offering)
        other_enrolled = _enroll(other_student, offering)
        group = _group_with(offering, [enrolled, other_enrolled])
        journal = svc.create_conversation(
            actor=instructor, kind=Conversation.Kind.JOURNAL,
            title="Alpha crew journal", course_offering=offering,
            points_possible=20, grade_weight=10, group=group,
        )
        return journal, group

    def test_members_and_staff_read_and_post(
        self, group_journal, instructor, student, other_student,
    ):
        journal, _group = group_journal
        for user in (student, other_student, instructor):
            assert svc.can_read(user, journal)
            assert svc.can_post(user, journal)
        svc.create_post(conversation=journal, author=student, body="Day 1")
        svc.create_post(conversation=journal, author=other_student, body="Day 2")
        listed = set(svc.visible_conversations(student)
                     .values_list("id", flat=True))
        assert journal.pk in listed

    def test_a_non_member_student_cannot_read_post_or_list(
        self, group_journal, offering,
    ):
        from tests.collaboration.conftest import make_user

        journal, _group = group_journal
        outsider = make_user("outsider", "student")
        _enroll(outsider, offering)
        assert not svc.can_read(outsider, journal)
        assert not svc.can_post(outsider, journal)
        listed = set(svc.visible_conversations(outsider)
                     .values_list("id", flat=True))
        assert journal.pk not in listed
        with pytest.raises(ValidationError):
            svc.create_post(conversation=journal, author=outsider, body="hi")

    def test_grades_are_per_member(
        self, group_journal, instructor, student, other_student, offering,
    ):
        from academic.models.gradebook import ScoreEntry

        journal, _group = group_journal
        svc.grade_participant(conversation=journal, actor=instructor,
                              student=student, score=18, feedback="Led well.")
        svc.grade_participant(conversation=journal, actor=instructor,
                              student=other_student, score=11,
                              feedback="Post more.")
        journal.refresh_from_db()
        entries = {
            e.student_id: e.earned_score
            for e in ScoreEntry.objects.filter(component=journal.grade_component)
        }
        assert entries == {student.pk: Decimal("18"),
                           other_student.pk: Decimal("11")}
        participants = svc.grading_participants(journal)
        assert {row["student"].id for row in participants} == {
            student.pk, other_student.pk}

    def test_only_staff_assign_a_group_and_only_to_a_journal(
        self, instructor, student, enrolled, offering,
    ):
        group = _group_with(offering, [enrolled])
        with pytest.raises(ValidationError):
            svc.create_conversation(
                actor=student, kind=Conversation.Kind.JOURNAL,
                title="Our journal", course_offering=offering, group=group,
            )
        with pytest.raises(ValidationError):
            svc.create_conversation(
                actor=instructor, kind=Conversation.Kind.DISCUSSION,
                title="Group discussion", course_offering=offering, group=group,
            )

    def test_group_must_belong_to_the_offering(
        self, instructor, student, offering, course, term,
    ):
        from academic.models.course import CourseOffering

        other_offering = CourseOffering.objects.create(
            course=course, term=term, section="B", instructor=instructor,
            status="published",
        )
        foreign = _group_with(other_offering, [], name="Foreign")
        with pytest.raises(ValidationError):
            svc.create_conversation(
                actor=instructor, kind=Conversation.Kind.JOURNAL,
                title="Wrong course", course_offering=offering, group=foreign,
            )


# ── API surface + grade privacy ─────────────────────────────────────────────

class TestGradingApi:
    def test_create_grade_and_student_privacy(
        self, instructor, student, other_student, enrolled, offering,
        enable_flags,
    ):
        enable_flags(conversations=True)
        _enroll(other_student, offering)
        staff = _client(instructor)

        created = staff.post(f"{API}/conversations/", {
            "kind": "discussion", "title": "API discussion",
            "course_offering": offering.pk,
            "points_possible": "20.00", "grade_weight": "10.00",
        }, format="json")
        assert created.status_code == 201, created.content
        body = created.json()
        assert body["is_graded"] is True
        assert body["points_possible"] == "20.00"
        assert body["can_grade"] is True
        conversation_id = body["id"]

        graded = staff.post(
            f"{API}/conversations/{conversation_id}/grade/",
            {"student_id": student.pk, "score": "17.00",
             "feedback": "Private feedback for one"},
            format="json",
        )
        assert graded.status_code == 200, graded.content
        assert graded.json()["grade"]["score"] == "17.00"
        assert graded.json()["grade_component"] is not None
        staff.post(
            f"{API}/conversations/{conversation_id}/grade/",
            {"student_id": other_student.pk, "score": "9.00",
             "feedback": "Private feedback for two"},
            format="json",
        )

        # Staff list: everyone, with grades.
        staff_grades = staff.get(
            f"{API}/conversations/{conversation_id}/grades/").json()
        assert staff_grades["can_grade"] is True
        assert {row["student_id"] for row in staff_grades["participants"]} == {
            student.pk, other_student.pk}

        # Student: only their own grade, nowhere the classmate's.
        mine = _client(student).get(
            f"{API}/conversations/{conversation_id}/grades/")
        assert mine.status_code == 200
        payload = mine.json()
        assert payload["can_grade"] is False
        assert "participants" not in payload
        assert payload["my_grade"]["score"] == "17.00"
        assert b"Private feedback for two" not in mine.content
        assert b"9.00" not in mine.content

        # The conversation payload carries my_grade, own row only.
        detail = _client(student).get(
            f"{API}/conversations/{conversation_id}/").json()
        assert detail["my_grade"]["feedback"] == "Private feedback for one"
        assert detail["can_grade"] is False

        # A student cannot grade or configure.
        assert _client(student).post(
            f"{API}/conversations/{conversation_id}/grade/",
            {"student_id": student.pk, "score": "20.00"}, format="json",
        ).status_code == 403
        assert _client(student).post(
            f"{API}/conversations/{conversation_id}/grading/",
            {"points_possible": "5.00"}, format="json",
        ).status_code == 403

    def test_group_journal_api_members_see_posts_not_grades(
        self, instructor, student, other_student, offering, enable_flags,
    ):
        enable_flags(conversations=True)
        enrolled = _enroll(student, offering)
        other_enrolled = _enroll(other_student, offering)
        group = _group_with(offering, [enrolled, other_enrolled])

        created = _client(instructor).post(f"{API}/conversations/", {
            "kind": "journal", "title": "Crew journal",
            "course_offering": offering.pk, "points_possible": "20.00",
            "group_id": group.pk,
        }, format="json")
        assert created.status_code == 201, created.content
        conversation_id = created.json()["id"]
        assert created.json()["group"] == group.pk
        assert created.json()["group_name"] == "Alpha"

        posted = _client(student).post(
            f"{API}/conversations/{conversation_id}/posts/",
            {"body": "Crew entry"}, format="json",
        )
        assert posted.status_code == 201, posted.content
        # The other member reads the post…
        posts = _client(other_student).get(
            f"{API}/conversations/{conversation_id}/posts/")
        assert posts.status_code == 200
        assert any(p["body"] == "Crew entry" for p in posts.json())

        _client(instructor).post(
            f"{API}/conversations/{conversation_id}/grade/",
            {"student_id": student.pk, "score": "18.00",
             "feedback": "Member one feedback"}, format="json",
        )
        # …but not the grade.
        theirs = _client(other_student).get(
            f"{API}/conversations/{conversation_id}/grades/")
        assert theirs.json()["my_grade"] is None
        assert b"Member one feedback" not in theirs.content
        assert b"18.00" not in theirs.content

    def test_configure_grading_via_api(
        self, instructor, student, enrolled, offering, enable_flags,
    ):
        enable_flags(conversations=True)
        journal = svc.create_conversation(
            actor=student, kind=Conversation.Kind.JOURNAL,
            title="Log", course_offering=offering,
        )
        response = _client(instructor).post(
            f"{API}/conversations/{journal.pk}/grading/",
            {"points_possible": "10.00", "grade_weight": "5.00"},
            format="json",
        )
        assert response.status_code == 200, response.content
        assert response.json()["is_graded"] is True
        journal.refresh_from_db()
        assert journal.points_possible == Decimal("10")
