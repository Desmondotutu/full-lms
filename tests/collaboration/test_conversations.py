"""
Sprint 19 task 2 — the communications suite engine.

The rules under test are the ones that decide who may read and who may write,
because they are the rules a new endpoint could get wrong in a way that is
invisible until it leaks somebody's journal.

Covered: journal privacy (author + teaching staff, *never* fellow students),
read-implies-post, locked and archived refusing writes through the service,
reply depth, mention resolution (including who a mention may reach at all),
wiki revisions being append-only with gap-free numbering, restore-by-append,
and moderation authority.
"""

import pytest
from django.core.exceptions import ValidationError

from collaboration import conversations as svc
from collaboration.models import Conversation, Post, WikiRevision

pytestmark = pytest.mark.django_db


def _discussion(offering, actor, **kw):
    return svc.create_conversation(
        actor=actor,
        kind=Conversation.Kind.DISCUSSION,
        title=kw.pop("title", "Ground school questions"),
        course_offering=offering,
        **kw,
    )


# ── Creation authority ───────────────────────────────────────────────────────


class TestCreationAuthority:
    def test_a_student_may_open_a_discussion(self, student, enrolled, offering):
        assert _discussion(offering, student).pk

    def test_a_student_may_open_a_journal_but_a_blog_is_staff_only(
        self,
        student,
        enrolled,
        offering,
        instructor,
    ):
        assert svc.create_conversation(
            actor=student,
            kind=Conversation.Kind.JOURNAL,
            title="My log",
            course_offering=offering,
        ).pk
        with pytest.raises(ValidationError):
            svc.create_conversation(
                actor=student,
                kind=Conversation.Kind.BLOG,
                title="My blog",
                course_offering=offering,
            )

    def test_instructors_may_open_blogs(self, instructor, offering):
        assert svc.create_conversation(
            actor=instructor,
            kind=Conversation.Kind.BLOG,
            title="Course notes",
            course_offering=offering,
        ).pk

    def test_a_non_member_may_open_nothing(self, other_student, offering):
        with pytest.raises(ValidationError):
            _discussion(offering, other_student)

    def test_tenant_wide_is_admin_only(self, institution_admin, instructor, offering):
        assert svc.create_conversation(
            actor=institution_admin,
            kind=Conversation.Kind.DISCUSSION,
            title="Welcome",
            tenant_wide=True,
        ).pk
        with pytest.raises(ValidationError):
            svc.create_conversation(
                actor=instructor,
                kind=Conversation.Kind.DISCUSSION,
                title="Not mine to post",
                tenant_wide=True,
            )

    def test_a_tenant_wide_conversation_may_not_also_name_a_course(
        self,
        institution_admin,
        offering,
    ):
        with pytest.raises(ValidationError):
            svc.create_conversation(
                actor=institution_admin,
                kind=Conversation.Kind.DISCUSSION,
                title="Both",
                tenant_wide=True,
                course_offering=offering,
            )

    def test_an_unknown_kind_is_refused(self, instructor, offering):
        with pytest.raises(ValidationError):
            svc.create_conversation(
                actor=instructor,
                kind="podcast",
                title="Nope",
                course_offering=offering,
            )


# ── Journal privacy ─────────────────────────────────────────────────────────


class TestJournalPrivacy:
    def _journal(self, student, offering):
        return svc.create_conversation(
            actor=student,
            kind=Conversation.Kind.JOURNAL,
            title="Weekly reflections",
            course_offering=offering,
        )

    def test_the_author_reads_it(self, student, enrolled, offering):
        assert svc.can_read(student, self._journal(student, offering))

    def test_teaching_staff_read_it(self, instructor, offering, student, enrolled):
        journal = self._journal(student, offering)
        assert svc.can_read(instructor, journal)

    def test_another_student_cannot_read_it(self, other_student, student, enrolled, offering):
        journal = self._journal(student, offering)
        assert not svc.can_read(other_student, journal)

    def test_it_is_absent_from_a_fellow_students_listing(
        self, other_student, student, enrolled, offering
    ):
        self._journal(student, offering)
        listed = set(svc.visible_conversations(other_student).values_list("id", flat=True))
        assert not listed & set(
            Conversation.objects.filter(kind=Conversation.Kind.JOURNAL).values_list("id", flat=True)
        )

    def test_staff_can_write_feedback_in_someone_elses_journal(
        self,
        instructor,
        student,
        enrolled,
        offering,
    ):
        """
        Feedback back into a flight-log reflection is the point of a journal —
        so staff may post, while fellow students still cannot read it at all.
        """
        journal = self._journal(student, offering)
        assert svc.can_read(instructor, journal)
        assert svc.can_post(instructor, journal)
        assert svc.create_post(
            conversation=journal,
            author=instructor,
            body="Good catch on the lift.",
        ).pk


# ── Posting ─────────────────────────────────────────────────────────────────


class TestPosting:
    def test_a_post_records_the_author_and_moves_last_activity(
        self,
        student,
        enrolled,
        offering,
    ):
        conversation = _discussion(offering, student)
        before = conversation.last_activity_at
        post = svc.create_post(
            conversation=conversation, author=student, body="Why does lift cancel drag?"
        )
        assert post.author_id == student.pk
        conversation.refresh_from_db()
        assert conversation.last_activity_at >= before

    def test_an_empty_body_is_refused(self, student, enrolled, offering):
        conversation = _discussion(offering, student)
        with pytest.raises(ValidationError):
            svc.create_post(conversation=conversation, author=student, body="   ")

    def test_a_non_member_cannot_post(self, other_student, student, enrolled, offering):
        conversation = _discussion(offering, student)
        with pytest.raises(ValidationError):
            svc.create_post(conversation=conversation, author=other_student, body="hi")

    def test_a_locked_conversation_refuses_new_posts(self, student, enrolled, offering):
        conversation = _discussion(offering, student)
        svc.set_locked(conversation=conversation, actor=student, locked=True)
        assert not svc.can_post(student, conversation)
        with pytest.raises(ValidationError):
            svc.create_post(conversation=conversation, author=student, body="after")

    def test_an_archived_conversation_refuses_new_posts(self, student, enrolled, offering):
        conversation = _discussion(offering, student)
        svc.set_archived(conversation=conversation, actor=student, archived=True)
        with pytest.raises(ValidationError):
            svc.create_post(conversation=conversation, author=student, body="after")

    def test_the_author_may_close_their_own_conversation(
        self,
        student,
        enrolled,
        offering,
    ):
        """A student who opened a discussion can lock it."""
        conversation = _discussion(offering, student)
        assert (
            svc.set_locked(
                conversation=conversation,
                actor=student,
                locked=True,
            ).is_locked
            is True
        )

    def test_a_non_author_student_may_not_close_it(
        self,
        student,
        other_student,
        instructor,
        enrolled,
        offering,
    ):
        from academic.models.enrollment import Enrollment

        conversation = _discussion(offering, student)
        Enrollment.objects.create(
            student=other_student,
            course_offering=offering,
            status="active",
        )
        with pytest.raises(ValidationError):
            svc.set_locked(conversation=conversation, actor=other_student, locked=True)

    def test_being_the_author_is_not_moderation(self, student, other_student, enrolled, offering):
        """
        Author-may-close must not leak into author-may-delete, or a student who
        opened a discussion could remove what classmates wrote in it.
        """
        from academic.models.enrollment import Enrollment

        conversation = _discussion(offering, student)
        Enrollment.objects.create(
            student=other_student,
            course_offering=offering,
            status="active",
        )
        peer_post = svc.create_post(
            conversation=conversation, author=other_student, body="Good question"
        )
        assert svc.can_moderate(student, conversation) is False
        with pytest.raises(ValidationError):
            svc.delete_post(post=peer_post, actor=student)


class TestThreading:
    def test_replies_nest_up_to_the_cap(self, student, enrolled, offering):
        conversation = _discussion(offering, student)
        root = svc.create_post(conversation=conversation, author=student, body="root")
        reply = svc.create_post(
            conversation=conversation, author=student, body="reply", parent=root
        )
        assert svc.MAX_REPLY_DEPTH >= 1
        assert reply.parent_id == root.pk

    def test_a_reply_deeper_than_the_cap_is_refused(self, student, enrolled, offering):
        conversation = _discussion(offering, student)
        post = svc.create_post(conversation=conversation, author=student, body="root")
        for level in range(svc.MAX_REPLY_DEPTH):
            post = svc.create_post(
                conversation=conversation, author=student, body=f"level {level}", parent=post
            )
        with pytest.raises(ValidationError):
            svc.create_post(conversation=conversation, author=student, body="too deep", parent=post)

    def test_a_parent_from_another_conversation_is_refused(self, student, enrolled, offering):
        first = _discussion(offering, student, title="One")
        second = _discussion(offering, student, title="Two")
        foreign = svc.create_post(conversation=second, author=student, body="elsewhere")
        with pytest.raises(ValidationError):
            svc.create_post(conversation=first, author=student, body="x", parent=foreign)


# ── Moderation ──────────────────────────────────────────────────────────────


class TestModeration:
    def test_an_author_may_delete_their_own_post(self, student, enrolled, offering):
        conversation = _discussion(offering, student)
        post = svc.create_post(conversation=conversation, author=student, body="oops")
        deleted = svc.delete_post(post=post, actor=student)
        assert deleted.is_deleted is True
        assert deleted.deleted_by_id == student.pk

    def test_a_fellow_student_may_not(self, student, other_student, enrolled, offering):
        conversation = _discussion(offering, student)
        post = svc.create_post(conversation=conversation, author=student, body="mine")
        with pytest.raises(ValidationError):
            svc.delete_post(post=post, actor=other_student)

    def test_staff_may_delete_any_post(self, student, instructor, enrolled, offering):
        conversation = _discussion(offering, student)
        post = svc.create_post(conversation=conversation, author=student, body="noise")
        assert svc.delete_post(post=post, actor=instructor).is_deleted is True

    def test_a_soft_deleted_post_keeps_its_row(self, student, enrolled, offering):
        conversation = _discussion(offering, student)
        post = svc.create_post(conversation=conversation, author=student, body="evidence")
        svc.delete_post(post=post, actor=student)
        assert Post.objects.filter(pk=post.pk).exists()


# ── Mentions ────────────────────────────────────────────────────────────────


class TestMentions:
    def test_a_mention_resolves_to_a_conversation_member(
        self, instructor, student, enrolled, offering
    ):
        conversation = _discussion(offering, student)
        target = instructor.email.split("@")[0]
        post = svc.create_post(
            conversation=conversation,
            author=student,
            body=f"@{target} could you check this?",
        )
        assert [m.user_id for m in post.mentions.all()] == [instructor.pk]

    def test_an_unknown_token_stays_plain_text(self, instructor, student, enrolled, offering):
        """A visible @ beats a mention sent to the wrong person."""
        conversation = _discussion(offering, student)
        post = svc.create_post(
            conversation=conversation, author=student, body="@nobodyatall are you there?"
        )
        assert post.mentions.count() == 0

    def test_a_mention_cannot_reach_someone_outside_the_conversation(
        self,
        student,
        other_student,
        instructor,
        enrolled,
        offering,
    ):
        conversation = _discussion(offering, student)
        outsider = other_student.email.split("@")[0]
        post = svc.create_post(
            conversation=conversation, author=student, body=f"@{outsider} look at this"
        )
        assert post.mentions.count() == 0

    def test_first_dot_last_resolves(self, student, enrolled, offering):
        conversation = _discussion(offering, student)
        peer = student.first_name.lower() + "." + student.last_name.lower()
        post = svc.create_post(conversation=conversation, author=student, body=f"@{peer} thoughts?")
        assert post.mentions.count() == 1


# ── Wiki ────────────────────────────────────────────────────────────────────


class TestWiki:
    def _wiki(self, instructor, offering):
        return svc.create_conversation(
            actor=instructor,
            kind=Conversation.Kind.WIKI,
            title="Ground school notes",
            course_offering=offering,
        )

    def test_the_first_save_is_revision_one_and_becomes_current(
        self,
        instructor,
        offering,
    ):
        wiki = self._wiki(instructor, offering)
        revision = svc.save_revision(
            conversation=wiki, user=instructor, title="Ground school notes", body="# Lift"
        )
        assert revision.number == 1
        wiki.refresh_from_db()
        assert wiki.current_revision_id == revision.pk

    def test_saves_number_sequentially(self, instructor, offering):
        wiki = self._wiki(instructor, offering)
        for i in range(3):
            svc.save_revision(conversation=wiki, user=instructor, body=f"v{i + 1}")
        assert [r.number for r in svc.revision_history(wiki)] == [3, 2, 1]

    def test_a_restore_appends_a_copy_rather_than_rewriting_history(
        self,
        instructor,
        offering,
    ):
        """
        History is the audit value: restoring revision 1 after revision 2 must
        leave revision 2 intact and add revision 3.
        """
        wiki = self._wiki(instructor, offering)
        svc.save_revision(conversation=wiki, user=instructor, body="original")
        svc.save_revision(conversation=wiki, user=instructor, body="mistake")
        restored = svc.restore_revision(conversation=wiki, user=instructor, number=1)

        assert restored.number == 3
        assert restored.body == "original"
        assert WikiRevision.objects.get(conversation=wiki, number=2).body == "mistake"

    def test_restoring_a_missing_revision_is_refused(self, instructor, offering):
        wiki = self._wiki(instructor, offering)
        with pytest.raises(ValidationError):
            svc.restore_revision(conversation=wiki, user=instructor, number=99)

    def test_only_a_wiki_keeps_revisions(self, student, enrolled, offering):
        discussion = _discussion(offering, student)
        with pytest.raises(ValidationError):
            svc.save_revision(conversation=discussion, user=student, body="x")

    def test_a_locked_wiki_refuses_saves(self, instructor, offering):
        wiki = self._wiki(instructor, offering)
        svc.set_locked(conversation=wiki, actor=instructor, locked=True)
        with pytest.raises(ValidationError):
            svc.save_revision(conversation=wiki, user=instructor, body="x")


# ── Participant-scoped conversations ────────────────────────────────────────


class TestParticipants:
    def test_a_participant_scoped_conversation_hides_non_participants(
        self,
        student,
        other_student,
        instructor,
        enrolled,
        offering,
    ):
        conversation = svc.create_conversation(
            actor=instructor,
            kind=Conversation.Kind.DISCUSSION,
            title="Exam board",
            course_offering=offering,
            visibility=Conversation.Visibility.PARTICIPANTS,
            participant_ids=[student.pk],
        )
        assert svc.can_read(student, conversation)
        assert not svc.can_read(other_student, conversation)
        # Staff always reach a course conversation.
        assert svc.can_read(instructor, conversation)


# ── Visibility listing ──────────────────────────────────────────────────────


class TestVisibleConversations:
    def test_a_member_sees_course_discussions_and_wikis(
        self,
        student,
        instructor,
        enrolled,
        offering,
    ):
        _discussion(offering, instructor)
        svc.create_conversation(
            actor=instructor,
            kind=Conversation.Kind.WIKI,
            title="Notes",
            course_offering=offering,
        )
        titles = set(svc.visible_conversations(student).values_list("title", flat=True))
        assert {"Ground school questions", "Notes"} <= titles

    def test_archived_conversations_drop_out_of_the_listing(
        self,
        student,
        instructor,
        enrolled,
        offering,
    ):
        conversation = _discussion(offering, instructor)
        svc.set_archived(conversation=conversation, actor=instructor, archived=True)
        assert not svc.visible_conversations(student).filter(pk=conversation.pk).exists()

    def test_a_tenant_wide_conversation_reaches_everyone(self, other_student, institution_admin):
        svc.create_conversation(
            actor=institution_admin,
            kind=Conversation.Kind.DISCUSSION,
            title="Welcome",
            tenant_wide=True,
        )
        assert other_student in [
            u
            for u in __import__("accounts.models", fromlist=["CustomUser"]).CustomUser.objects.all()
        ]
        assert svc.visible_conversations(other_student).filter(title="Welcome").exists()

    def test_an_anonymous_caller_sees_nothing(self, student, instructor, enrolled, offering):
        from django.contrib.auth.models import AnonymousUser

        _discussion(offering, instructor)
        assert svc.visible_conversations(AnonymousUser()).count() == 0

    def test_a_student_who_completed_the_course_still_sees_it(
        self,
        student,
        other_student,
        instructor,
        offering,
    ):
        """
        A completed enrolment still counts as course membership.

        Regression: visible_conversations filtered enrolments on
        status="active" while can_read used MEMBERSHIP_STATUSES, so a student
        who had finished the course passed the per-conversation check and was
        then never shown the conversation in the index — the detail endpoint
        would have served it. Every fixture in this module enrols with
        status="active", so nothing here could have caught it.
        """
        from academic.models.enrollment import Enrollment

        conversation = _discussion(offering, instructor)
        Enrollment.objects.create(
            student=other_student,
            course_offering=offering,
            status="completed",
        )
        assert svc.can_read(other_student, conversation) is True
        assert svc.visible_conversations(other_student).filter(pk=conversation.pk).exists()

    def test_a_dropped_enrolment_loses_course_membership(
        self,
        student,
        other_student,
        instructor,
        offering,
    ):
        """The other end of the same boundary: dropped is not membership."""
        from academic.models.enrollment import Enrollment

        conversation = _discussion(offering, instructor)
        Enrollment.objects.create(
            student=other_student,
            course_offering=offering,
            status="dropped",
        )
        assert svc.can_read(other_student, conversation) is False
        assert not svc.visible_conversations(other_student).filter(pk=conversation.pk).exists()

    def test_the_listing_and_the_permission_check_never_disagree(
        self,
        other_student,
        instructor,
        offering,
        enrolled,
    ):
        """
        The index and can_read are two code paths over the same question, so
        pin them together: for every status in Enrollment.STATUS_CHOICES, the
        listing must agree with can_read. This is the assertion that would have
        failed when the two paths used different vocabularies.
        """
        from academic.models.enrollment import Enrollment

        conversation = _discussion(offering, instructor)
        probe = other_student
        for status, _label in Enrollment.STATUS_CHOICES:
            Enrollment.objects.create(
                student=probe,
                course_offering=offering,
                status=status,
            )
            listed = svc.visible_conversations(probe).filter(pk=conversation.pk).exists()
            readable = svc.can_read(probe, conversation)
            assert listed is readable, f"status={status!r}: listed={listed} but can_read={readable}"
            Enrollment.objects.filter(student=probe).delete()
