"""Residual RBAC gaps after the 28 Dec 2026 menu/access ruling.

The ruling closed the menus and the draft-desk list, and honestly
reported three holes left behind:

1. an instructor who knew a draft ID could still approve/publish a
   colleague's AI draft — ``ai.drafts._may_oversee`` was role-only,
   with no ownership or course scoping;
2. SRS deck CRUD was any-authenticated — anyone could edit or delete
   anyone else's deck (and its cards);
3. requesting an AI evaluation was any-authenticated, while reading
   the results already needed ``assessment.grade`` / ``ai.audit.view``.

The fixes pinned here:

- Draft oversight is whole-desk only for institution/platform/AI
  administrators and ``ai.audit.view`` holders. Instructor / chief /
  head-of-training / examination-manager / auditor oversight is
  scoped to drafts they requested (self-approval, 27 Dec 2026 ruling,
  audit-labelled) plus drafts on a course offering they staff
  (primary instructor or a non-learner ``TeachingAssignment``).
  Submit/revise get the same scoping at engine level. Refusals are
  the existing audited 403 ``not_reviewer``, never a silent 500.
- Deck/card *writes* are creator-or-administrator; reads stay
  authenticated so learners can practise from shared decks.
- ``request_evaluation`` is gated like the evaluation reads.
"""
from __future__ import annotations

import uuid
from datetime import date

import pytest
from rest_framework.test import APIClient

pytestmark = pytest.mark.django_db

TEST_DOMAIN = "test.localhost"


def _user(prefix, role, **extra):
    from accounts.models.custom_user import CustomUser

    return CustomUser.objects.create_user(
        email=f"{prefix}_{uuid.uuid4().hex[:8]}@aviatolms.com",
        password="TestPass123!",
        first_name=prefix.title(),
        last_name="Tester",
        role=role,
        is_active=True,
        **extra,
    )


def _client(user):
    c = APIClient(SERVER_NAME=TEST_DOMAIN)
    c.force_authenticate(user)
    return c


def _grant(user, *permissions):
    """Explicit grant: admin assigns a CustomRole carrying permissions."""
    from accounts.models.custom_role import (
        CustomRole,
        CustomRolePermission,
        CustomUserRoleAssignment,
    )

    role = CustomRole.objects.create(
        name=f"grant-{uuid.uuid4().hex[:8]}", is_active=True,
    )
    for perm in permissions:
        obj, _ = CustomRolePermission.objects.get_or_create(permission=perm)
        role.permissions.add(obj)
    CustomUserRoleAssignment.objects.create(user=user, role=role)
    return role


@pytest.fixture
def offering(db):
    from academic.models.course import Course, CourseOffering
    from academic.models.institution import AcademicSession, Institution, Term

    institution = Institution.objects.create(name="Residual RBAC Academy")
    course = Course.objects.create(
        institution=institution, code=f"RB{uuid.uuid4().hex[:6]}",
        title="Residual RBAC Course")
    session = AcademicSession.objects.create(
        institution=institution, name="AY", code=f"AY{uuid.uuid4().hex[:6]}",
        start_date=date(2026, 9, 1), end_date=date(2027, 8, 31))
    term = Term.objects.create(
        session=session, name="Term 1", code=f"T{uuid.uuid4().hex[:6]}",
        start_date=date(2026, 9, 1), end_date=date(2026, 12, 18),
        registration_open=date(2026, 6, 1), registration_close=date(2026, 9, 15),
        add_deadline=date(2026, 9, 22), drop_deadline=date(2026, 10, 6),
        grade_submission_deadline=date(2026, 12, 20))
    return CourseOffering.objects.create(
        course=course, term=term, section="01", status="open")


def _draft(requester, offering=None, status="in_review"):
    from ai.models import AIContentDraft

    return AIContentDraft.objects.create(
        kind="assessment", title="Proposed bank",
        body={"questions": ["Q1"]}, status=status,
        requested_by=requester, course_offering=offering,
    )


# ── 1. AI draft oversight ────────────────────────────────────────────────────

class TestDraftOversightScoping:
    def test_instructor_cannot_approve_a_colleagues_draft_by_id(self):
        from ai import drafts
        from ai.models import AIDraftEvent

        author = _user("rbauthor", "instructor")
        colleague = _user("rbcolleague", "instructor")
        draft = _draft(author)

        with pytest.raises(drafts.AIDraftRefused) as exc:
            drafts.approve(actor=colleague, draft=draft)

        assert exc.value.status == 403
        assert exc.value.code == "not_reviewer"
        draft.refresh_from_db()
        assert draft.status == "in_review"
        # The refusal is audited, like every other transition.
        event = AIDraftEvent.objects.filter(
            draft=draft, action="refused").latest("pk")
        assert event.actor_id == colleague.pk
        assert event.code == "not_reviewer"

    def test_instructor_cannot_publish_or_reject_a_colleagues_draft(self):
        from ai import drafts

        author = _user("rbauthor", "instructor")
        colleague = _user("rbcolleague", "instructor")
        draft = _draft(author, status="approved")

        with pytest.raises(drafts.AIDraftRefused) as exc:
            drafts.publish(actor=colleague, draft=draft)
        assert exc.value.status == 403

        draft.status = "in_review"
        draft.save(update_fields=["status"])
        with pytest.raises(drafts.AIDraftRefused) as exc:
            drafts.reject(actor=colleague, draft=draft, reason="No.")
        assert exc.value.status == 403
        draft.refresh_from_db()
        assert draft.status == "in_review"

    def test_instructor_cannot_approve_a_colleagues_draft_over_the_api(self):
        author = _user("rbauthor", "instructor")
        colleague = _user("rbcolleague", "instructor")
        draft = _draft(author)

        response = _client(colleague).post(
            f"/api/ai/drafts/{draft.pk}/approve/", {}, format="json")

        assert response.status_code == 403
        assert response.data["code"] == "not_reviewer"

    @pytest.mark.parametrize("role", [
        "chief_instructor", "head_of_training",
        "examination_manager", "auditor",
    ])
    def test_oversight_posts_are_scoped_too(self, role):
        from ai import drafts

        author = _user("rbauthor", "instructor")
        overseer = _user("rboverseer", role)
        draft = _draft(author)

        with pytest.raises(drafts.AIDraftRefused) as exc:
            drafts.approve(actor=overseer, draft=draft)
        assert exc.value.status == 403

    def test_instructor_still_approves_and_publishes_their_own_draft(self):
        """27 Dec 2026 self-approval ruling, audit-labelled."""
        from ai import drafts
        from ai.models import AIDraftEvent

        author = _user("rbauthor", "instructor")
        draft = _draft(author, status="draft")

        drafts.submit_for_review(actor=author, draft=draft)
        drafts.approve(actor=author, draft=draft)
        drafts.publish(actor=author, draft=draft)

        draft.refresh_from_db()
        assert draft.status == "published"
        approved = AIDraftEvent.objects.get(draft=draft, action="approved")
        assert approved.actor_id == author.pk
        assert approved.detail == "self-approved"

    @pytest.mark.parametrize("role", [
        "institution_admin", "platform_admin", "ai_administrator",
    ])
    def test_administrators_keep_whole_desk_oversight(self, role):
        from ai import drafts

        author = _user("rbauthor", "instructor")
        admin = _user("rbadmin", role)
        draft = _draft(author)

        drafts.approve(actor=admin, draft=draft)
        drafts.publish(actor=admin, draft=draft)

        draft.refresh_from_db()
        assert draft.status == "published"

    def test_ai_audit_view_holder_keeps_whole_desk_oversight(self):
        from ai import drafts

        author = _user("rbauthor", "instructor")
        auditor = _user("rbauditgrant", "course_admin")
        _grant(auditor, "ai.audit.view")
        draft = _draft(author)

        drafts.approve(actor=auditor, draft=draft)

        draft.refresh_from_db()
        assert draft.status == "approved"

    def test_course_staff_may_oversee_drafts_on_their_offering(self, offering):
        from academic.models import TeachingAssignment
        from ai import drafts

        author = _user("rbauthor", "instructor")
        staff = _user("rbstaff", "instructor")
        TeachingAssignment.objects.create(
            user=staff, offering=offering, role="instructor")
        draft = _draft(author, offering=offering)

        drafts.approve(actor=staff, draft=draft)

        draft.refresh_from_db()
        assert draft.status == "approved"

    def test_primary_instructor_may_oversee_drafts_on_their_offering(
            self, offering):
        from ai import drafts

        author = _user("rbauthor", "instructor")
        primary = _user("rbprimary", "instructor")
        offering.instructor = primary
        offering.save(update_fields=["instructor"])
        draft = _draft(author, offering=offering)

        drafts.approve(actor=primary, draft=draft)

        draft.refresh_from_db()
        assert draft.status == "approved"

    def test_learner_assignment_is_not_course_staff(self, offering):
        from academic.models import TeachingAssignment
        from ai import drafts

        author = _user("rbauthor", "instructor")
        # A senior student holding a learner course role, with an
        # instructor system role, is not staff on the offering.
        learner = _user("rblearner", "instructor")
        TeachingAssignment.objects.create(
            user=learner, offering=offering, role="student")
        draft = _draft(author, offering=offering)

        with pytest.raises(drafts.AIDraftRefused) as exc:
            drafts.approve(actor=learner, draft=draft)
        assert exc.value.status == 403

    def test_colleague_cannot_submit_or_revise_anothers_draft(self):
        from ai import drafts

        author = _user("rbauthor", "instructor")
        colleague = _user("rbcolleague", "instructor")
        draft = _draft(author, status="draft")

        with pytest.raises(drafts.AIDraftRefused) as exc:
            drafts.submit_for_review(actor=colleague, draft=draft)
        assert exc.value.status == 403

        with pytest.raises(drafts.AIDraftRefused) as exc:
            drafts.revise(actor=colleague, draft=draft,
                          body={"questions": ["rewritten"]})
        assert exc.value.status == 403

        # The requester still can.
        drafts.submit_for_review(actor=author, draft=draft)
        draft.refresh_from_db()
        assert draft.status == "in_review"


# ── 2. SRS deck CRUD ─────────────────────────────────────────────────────────

class TestSrsDeckOwnerScoping:
    def _deck(self, owner):
        from language.models import Deck

        return Deck.objects.create(
            title="Owner deck", deck_type="vocabulary", language="en",
            created_by=owner)

    def test_other_users_cannot_edit_or_delete_a_deck(self):
        owner = _user("rbdeckowner", "instructor")
        other = _user("rbdeckother", "instructor")
        student = _user("rbdeckstudent", "student")
        deck = self._deck(owner)

        for actor in (other, student):
            patched = _client(actor).patch(
                f"/api/srs/decks/{deck.pk}/",
                {"title": "Hijacked"}, format="json")
            assert patched.status_code == 403
            deleted = _client(actor).delete(f"/api/srs/decks/{deck.pk}/")
            assert deleted.status_code == 403

        deck.refresh_from_db()
        assert deck.title == "Owner deck"

    def test_owner_and_admin_can_write_and_reads_stay_open(self):
        owner = _user("rbdeckowner", "instructor")
        admin = _user("rbdeckadmin", "institution_admin")
        student = _user("rbdeckstudent", "student")
        deck = self._deck(owner)

        # Practice reads are not owner-scoped.
        assert _client(student).get(
            f"/api/srs/decks/{deck.pk}/").status_code == 200
        assert _client(student).get("/api/srs/decks/").status_code == 200

        patched = _client(owner).patch(
            f"/api/srs/decks/{deck.pk}/",
            {"title": "Renamed by owner"}, format="json")
        assert patched.status_code == 200

        assert _client(admin).delete(
            f"/api/srs/decks/{deck.pk}/").status_code == 204

    def test_cards_follow_their_decks_owner(self):
        from language.models import CardItem

        owner = _user("rbdeckowner", "instructor")
        other = _user("rbdeckother", "instructor")
        deck = self._deck(owner)
        card = CardItem.objects.create(
            deck=deck, item_type="vocabulary",
            content={"front": "hola", "back": "hello"})

        created = _client(other).post("/api/srs/cards/", {
            "deck": deck.pk, "item_type": "vocabulary",
            "content": {"front": "x", "back": "y"},
        }, format="json")
        assert created.status_code == 403

        patched = _client(other).patch(
            f"/api/srs/cards/{card.pk}/",
            {"content": {"front": "hijacked", "back": "y"}}, format="json")
        assert patched.status_code == 403

        deleted = _client(other).delete(f"/api/srs/cards/{card.pk}/")
        assert deleted.status_code == 403

        own = _client(owner).post("/api/srs/cards/", {
            "deck": deck.pk, "item_type": "vocabulary",
            "content": {"front": "gracias", "back": "thanks"},
        }, format="json")
        assert own.status_code == 201

    def test_card_cannot_be_moved_into_anothers_deck(self):
        from language.models import CardItem

        owner = _user("rbdeckowner", "instructor")
        other = _user("rbdeckother", "instructor")
        own_deck = self._deck(other)
        card = CardItem.objects.create(
            deck=own_deck, item_type="vocabulary",
            content={"front": "hola", "back": "hello"})
        target = self._deck(owner)

        moved = _client(other).patch(
            f"/api/srs/cards/{card.pk}/",
            {"deck": target.pk}, format="json")
        assert moved.status_code == 403
        card.refresh_from_db()
        assert card.deck_id == own_deck.pk


# ── 3. AI evaluation requests ────────────────────────────────────────────────

class TestAiEvaluationRequestScoping:
    PAYLOAD = {
        "evaluation_type": "writing_score",
        "input_content": "The essay text here",
        "capability": "writing_scoring",
    }

    def test_student_cannot_request_an_evaluation(self):
        student = _user("rbevalstudent", "student")

        response = _client(student).post(
            "/api/ai/evaluations/request_evaluation/",
            self.PAYLOAD, format="json")

        assert response.status_code == 403

    def test_grading_staff_can_request_an_evaluation(self, monkeypatch):
        from ai.models import AIEvaluationResult, AIModel, PromptTemplate
        from language.api import phase5_views

        model = AIModel.objects.create(
            provider="test", model_id="gpt-4", version="2026-07",
            display_name="GPT-4", capabilities=["writing_scoring"],
            deployment_status="production")
        prompt = PromptTemplate.objects.create(
            name="rb-scoring", capability="writing_scoring", version=1,
            template_body="Score: {essay}", variables=["essay"])
        result = AIEvaluationResult.objects.create(
            evaluation_type="writing_score", input_hash="abc",
            model=model, prompt_template=prompt, status="completed")
        monkeypatch.setattr(
            phase5_views.AIServiceProvider, "evaluate",
            staticmethod(lambda **kwargs: result))

        instructor = _user("rbevalinstructor", "instructor")
        response = _client(instructor).post(
            "/api/ai/evaluations/request_evaluation/",
            self.PAYLOAD, format="json")

        assert response.status_code == 201
        assert response.data["id"] == result.pk
