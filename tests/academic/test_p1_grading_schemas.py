"""P1 item 9 (audit E13): pass marks + grading schemas.

- Assignment pass_grade defaults to the TOE pass mark (70).
- 'competence' is a valid GradingScale type with band validation.
- Seed presets (letter @70 passing, CBTA/DG 80%, competence) are
  idempotent and repair the old letter scale whose D band passed at 60.
- A course's grading scale can be attached/cleared through the API.
- Only one scale per institution is the default.
"""
import io
import uuid
from decimal import Decimal

import pytest
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.management import call_command
from rest_framework.test import APIClient

from academic.models import Course, GradePoint, GradingScale, Institution
from academic.models.activity_types import Assignment
from academic.services.grading_scale_presets import ensure_grading_scale_presets
from core.constants import DEFAULT_PASS_MARK

pytestmark = pytest.mark.django_db


@pytest.fixture
def institution(db):
    suffix = uuid.uuid4().hex[:6]
    return Institution.objects.create(
        name=f"P1 Inst {suffix}", short_name=f"P1{suffix}",
    )


class TestAssignmentPassGradeDefault:
    def test_model_default_is_toe_70(self):
        field = Assignment._meta.get_field("pass_grade")
        assert field.default == DEFAULT_PASS_MARK == Decimal("70")
        assert Assignment(title="x").pass_grade == Decimal("70")

    def test_serializer_omitted_pass_grade_defaults_to_70(self, institution):
        # No serializer/service layer hardcodes 50: omitting pass_grade
        # leaves it out of validated_data and the model default (70)
        # applies on create.
        from datetime import date

        from academic.api.activity_type_serializers import AssignmentSerializer
        from academic.models import AcademicSession, CourseOffering, Term

        session = AcademicSession.objects.create(
            institution=institution, name="2026",
            start_date=date(2026, 1, 1), end_date=date(2026, 12, 31),
        )
        term = Term.objects.create(
            session=session, name="Fall", code="F26",
            start_date=date(2026, 9, 1), end_date=date(2026, 12, 20),
            registration_open=date(2026, 8, 1),
            registration_close=date(2026, 9, 15),
            add_deadline=date(2026, 9, 10), drop_deadline=date(2026, 9, 20),
            grade_submission_deadline=date(2026, 12, 20),
        )
        course = Course.objects.create(
            institution=institution, code="P1C", title="P1 Course", credits=3,
        )
        offering = CourseOffering.objects.create(course=course, term=term)
        serializer = AssignmentSerializer(
            data={"title": "x", "offering": offering.id},
        )
        assert serializer.is_valid(), serializer.errors
        assignment = serializer.save()
        assert assignment.pass_grade == Decimal("70")


class TestCompetenceSchema:
    def _scale(self, institution, **kw):
        return GradingScale.objects.create(
            institution=institution, name=kw.pop("name", "Comp"),
            scale_type=kw.pop("scale_type", "competence"), **kw,
        )

    def test_competence_type_accepted_and_bands_derive_passing(self, institution):
        scale = self._scale(institution)
        competent = GradePoint.objects.create(
            grading_scale=scale, letter_grade="Competent",
            grade_point=Decimal("1.00"), min_percentage=Decimal("70"),
            max_percentage=Decimal("100"), is_passing=False, sort_order=0,
        )
        nyc = GradePoint.objects.create(
            grading_scale=scale, letter_grade="Not Yet Competent",
            grade_point=Decimal("0.00"), min_percentage=Decimal("0"),
            max_percentage=Decimal("69.99"), is_passing=True, sort_order=1,
        )
        # is_passing is derived from the verdict label, never contradictory.
        assert competent.is_passing is True
        assert nyc.is_passing is False
        assert scale.grade_for_percentage(85).letter_grade == "Competent"
        assert scale.grade_for_percentage(50).letter_grade == "Not Yet Competent"

    def test_competence_rejects_non_verdict_label(self, institution):
        scale = self._scale(institution)
        with pytest.raises(ValidationError):
            GradePoint.objects.create(
                grading_scale=scale, letter_grade="B",
                grade_point=Decimal("3.00"), min_percentage=Decimal("80"),
                max_percentage=Decimal("89.99"),
            )

    def test_invalid_scale_type_rejected(self, institution):
        with pytest.raises(ValidationError):
            self._scale(institution, name="Bad", scale_type="numeric")

    def test_band_range_validation(self, institution):
        scale = self._scale(institution, name="Letter", scale_type="letter")
        with pytest.raises(ValidationError):
            GradePoint.objects.create(
                grading_scale=scale, letter_grade="A",
                grade_point=Decimal("4.00"), min_percentage=Decimal("90"),
                max_percentage=Decimal("80"),
            )
        with pytest.raises(ValidationError):
            GradePoint.objects.create(
                grading_scale=scale, letter_grade="A",
                grade_point=Decimal("4.00"), min_percentage=Decimal("90"),
                max_percentage=Decimal("101"),
            )

    def test_single_default_per_institution(self, institution):
        first = self._scale(
            institution, name="First", scale_type="letter", is_default=True,
        )
        second = self._scale(
            institution, name="Second", scale_type="letter", is_default=True,
        )
        first.refresh_from_db()
        second.refresh_from_db()
        assert first.is_default is False
        assert second.is_default is True


class TestSeedPresets:
    def test_presets_and_idempotency(self, institution):
        scales = ensure_grading_scale_presets(institution)
        counts = {
            key: (scale.pk, scale.grade_points.count())
            for key, scale in scales.items()
        }
        again = ensure_grading_scale_presets(institution)
        assert {
            key: (scale.pk, scale.grade_points.count())
            for key, scale in again.items()
        } == counts
        assert GradingScale.objects.filter(institution=institution).count() == 3

        letter = scales["letter"]
        assert letter.is_default is True
        bands = {gp.letter_grade: gp for gp in letter.grade_points.all()}
        # Passing threshold aligned to TOE 70 (D at 60 no longer passes).
        assert bands["C"].is_passing is True
        assert bands["C-"].is_passing is False
        assert bands["D"].is_passing is False
        assert bands["F"].is_passing is False

        cbta = scales["cbta_dg"]
        assert cbta.scale_type == "pass_fail"
        passing = cbta.grade_points.get(is_passing=True)
        assert passing.min_percentage == Decimal("80.00")
        assert cbta.grade_for_percentage(79).is_passing is False
        assert cbta.grade_for_percentage(80).is_passing is True

        competence = scales["competence"]
        assert competence.scale_type == "competence"
        assert competence.grade_for_percentage(70).letter_grade == "Competent"
        assert (
            competence.grade_for_percentage(69).letter_grade
            == "Not Yet Competent"
        )

    def test_seed_repairs_old_letter_bands(self, institution):
        # Simulate the pre-P1 seed: D marked passing.
        scale = GradingScale.objects.create(
            institution=institution, name="Standard 4.0 Scale",
            scale_type="letter", is_default=True,
        )
        GradePoint.objects.create(
            grading_scale=scale, letter_grade="D",
            grade_point=Decimal("1.00"), min_percentage=Decimal("60"),
            max_percentage=Decimal("62.99"), is_passing=True, sort_order=9,
        )
        ensure_grading_scale_presets(institution)
        assert scale.grade_points.get(letter_grade="D").is_passing is False

    def test_seed_command_idempotent(self, institution):
        for _ in range(2):
            call_command(
                "seed_grading_scales",
                institution_id=institution.id, stdout=io.StringIO(),
            )
        assert GradingScale.objects.filter(institution=institution).count() == 3
        assert GradePoint.objects.filter(
            grading_scale__institution=institution,
        ).count() == 11 + 2 + 2


class TestCourseGradingScaleAttachApi:
    def test_attach_and_clear(self, institution):
        scales = ensure_grading_scale_presets(institution)
        course = Course.objects.create(
            institution=institution, code="DG101", title="Dangerous Goods",
            credits=3, level="professional",
        )
        assert course.grading_scale_id is None

        admin = get_user_model().objects.create(
            email=f"p1admin_{uuid.uuid4().hex[:6]}@test.com",
            first_name="A", last_name="D",
            role="institution_admin", is_active=True,
        )
        client = APIClient()
        client.force_authenticate(user=admin)

        resp = client.patch(
            f"/api/courses/{course.id}/",
            {"grading_scale": scales["cbta_dg"].id}, format="json",
        )
        assert resp.status_code == 200, resp.content
        assert resp.data["grading_scale"] == scales["cbta_dg"].id
        course.refresh_from_db()
        assert course.grading_scale_id == scales["cbta_dg"].id

        resp = client.patch(
            f"/api/courses/{course.id}/",
            {"grading_scale": None}, format="json",
        )
        assert resp.status_code == 200, resp.content
        assert resp.data["grading_scale"] is None
        course.refresh_from_db()
        assert course.grading_scale_id is None
