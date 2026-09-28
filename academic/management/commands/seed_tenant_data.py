"""
Seed a tenant schema with sample academic data for testing.

Usage:
    python manage.py seed_tenant_data --schema=test

Creates: institution, department, program, grading scale + grade points,
academic session + terms, courses with offerings, users (admin, instructor,
student), enrollments, assessment components with scores, and published
grade records.
"""
from datetime import date, timedelta
from decimal import Decimal

from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction
from django.utils import timezone

from accounts.models import CustomUser


def _serialize_for_json(obj):
    """Recursively convert Decimal values to strings for JSONField storage."""
    if isinstance(obj, Decimal):
        return str(obj)
    if isinstance(obj, dict):
        return {k: _serialize_for_json(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_serialize_for_json(v) for v in obj]
    return obj
from academic.models import (
    Institution, Department, Program,
    AcademicSession, Term,
    GradingScale, GradePoint,
    Course, CourseOffering, CourseModule, ContentItem,
    Enrollment,
    AssessmentComponent, ScoreEntry, GradeRecord,
)


class Command(BaseCommand):
    help = __doc__

    def add_arguments(self, parser):
        parser.add_argument(
            "--schema",
            required=True,
            help="Tenant schema name to seed (e.g. 'test')",
        )
        parser.add_argument(
            "--clean",
            action="store_true",
            help="Delete existing data before seeding",
        )

    def handle(self, *args, **options):
        schema = options["schema"]
        clean = options["clean"]

        self.stdout.write(f"Setting schema to '{schema}'...")
        connection.set_schema(schema)

        if clean:
            self._clean()

        with transaction.atomic():
            self._seed_institution()
            self._seed_grading_scale()
            self._seed_users()
            self._seed_session_and_term()
            self._seed_courses()
            self._seed_enrollments()
            self._seed_assessments_and_scores()
            self._seed_grades()

        self.stdout.write(self.style.SUCCESS("\nSeed complete!"))
        self._print_summary()

    def _clean(self):
        self.stdout.write("Cleaning existing data...")
        models = [
            GradeRecord, ScoreEntry, AssessmentComponent,
            Enrollment, CourseOffering, CourseModule, ContentItem,
            Course, Term, AcademicSession,
            GradePoint, GradingScale,
            Program, Department, Institution,
        ]
        for model in models:
            model.objects.all().delete()
        CustomUser.objects.filter(is_global_user=False).delete()

    # ── seeds ──────────────────────────────────────────────────────────

    def _seed_institution(self):
        self.stdout.write("Creating institution...")
        self.institution, _ = Institution.objects.get_or_create(
            name="Aviato University",
            defaults={
                "short_name": "AVU",
                "description": "Default institution for seed data.",
                "email": "admin@aviatouniversity.edu",
                "website": "https://aviatouniversity.edu",
            },
        )
        self.department, _ = Department.objects.get_or_create(
            institution=self.institution,
            code="CS",
            defaults={"name": "Computer Science"},
        )
        self.program, _ = Program.objects.update_or_create(
            code="BSCS",
            defaults={
                "institution": self.institution,
                "name": "B.Sc. Computer Science",
                "department": self.department,
                "program_type": "bachelor",
                "total_credits_required": 120,
                "core_credits_required": 80,
                "elective_credits_required": 40,
            },
        )

    def _seed_grading_scale(self):
        self.stdout.write("Creating grading scale...")
        self.scale, _ = GradingScale.objects.get_or_create(
            institution=self.institution,
            name="Standard 4.0 Scale",
            defaults={
                "scale_type": "letter",
                "is_default": True,
            },
        )
        grades = [
            ("A", "4.00", "90.00", "100.00", True, 0),
            ("A-", "3.67", "87.00", "89.99", True, 1),
            ("B+", "3.33", "83.00", "86.99", True, 2),
            ("B", "3.00", "80.00", "82.99", True, 3),
            ("B-", "2.67", "77.00", "79.99", True, 4),
            ("C+", "2.33", "73.00", "76.99", True, 5),
            ("C", "2.00", "70.00", "72.99", True, 6),
            ("C-", "1.67", "67.00", "69.99", True, 7),
            ("D+", "1.33", "63.00", "66.99", True, 8),
            ("D", "1.00", "60.00", "62.99", True, 9),
            ("F", "0.00", "0.00", "59.99", False, 10),
        ]
        for letter, gp, lo, hi, passing, order in grades:
            GradePoint.objects.get_or_create(
                grading_scale=self.scale,
                letter_grade=letter,
                defaults={
                    "grade_point": Decimal(gp),
                    "min_percentage": Decimal(lo),
                    "max_percentage": Decimal(hi),
                    "is_passing": passing,
                    "sort_order": order,
                },
            )

    def _seed_users(self):
        self.stdout.write("Creating users...")

        self.admin_user, _ = CustomUser.objects.update_or_create(
            email="admin@aviato.test",
            defaults={
                "staff_id": "ADM001",
                "first_name": "Alice",
                "last_name": "Admin",
                "role": "tenant_admin",
                "is_staff": True,
                "is_active": True,
                "phone_number": "+254700000001",
            },
        )
        self.admin_user.set_password("admin123")
        self.admin_user.save()

        self.instructor, _ = CustomUser.objects.update_or_create(
            email="instructor@aviato.test",
            defaults={
                "staff_id": "INS001",
                "first_name": "Bob",
                "last_name": "Instructor",
                "role": "instructor",
                "is_staff": True,
                "is_active": True,
                "phone_number": "+254700000002",
            },
        )
        self.instructor.set_password("instructor123")
        self.instructor.save()

        self.student1, _ = CustomUser.objects.update_or_create(
            email="student1@aviato.test",
            defaults={
                "staff_id": "STU001",
                "first_name": "Charlie",
                "last_name": "Student",
                "role": "student",
                "is_active": True,
                "phone_number": "+254700000003",
            },
        )
        self.student1.set_password("student123")
        self.student1.save()

        self.student2, _ = CustomUser.objects.update_or_create(
            email="student2@aviato.test",
            defaults={
                "staff_id": "STU002",
                "first_name": "Diana",
                "last_name": "Learner",
                "role": "student",
                "is_active": True,
                "phone_number": "+254700000004",
            },
        )
        self.student2.set_password("student123")
        self.student2.save()

        self.registrar, _ = CustomUser.objects.update_or_create(
            email="registrar@aviato.test",
            defaults={
                "staff_id": "REG001",
                "first_name": "Emily",
                "last_name": "Registrar",
                "role": "registrar",
                "is_staff": True,
                "is_active": True,
                "phone_number": "+254700000005",
            },
        )
        self.registrar.set_password("registrar123")
        self.registrar.save()

        self.observer, _ = CustomUser.objects.update_or_create(
            email="observer@aviato.test",
            defaults={
                "staff_id": "OBS001",
                "first_name": "Frank",
                "last_name": "Observer",
                "role": "observer",
                "is_active": True,
                "phone_number": "+254700000006",
            },
        )
        self.observer.set_password("observer123")
        self.observer.save()

        self.instructor2, _ = CustomUser.objects.update_or_create(
            email="instructor2@aviato.test",
            defaults={
                "staff_id": "INS002",
                "first_name": "Grace",
                "last_name": "Professor",
                "role": "instructor",
                "is_staff": True,
                "is_active": True,
                "phone_number": "+254700000007",
            },
        )
        self.instructor2.set_password("instructor123")
        self.instructor2.save()

    def _seed_session_and_term(self):
        self.stdout.write("Creating academic session & term...")
        today = date.today()

        self.session, _ = AcademicSession.objects.get_or_create(
            institution=self.institution,
            code="AY2026-27",
            defaults={
                "name": "Academic Year 2026-2027",
                "start_date": today.replace(month=9, day=1),
                "end_date": today.replace(year=today.year + 1, month=6, day=30),
                "is_current": True,
            },
        )

        self.term, _ = Term.objects.get_or_create(
            session=self.session,
            code="FA2026",
            defaults={
                "name": "Fall Semester 2026",
                "term_type": "semester",
                "start_date": today.replace(month=9, day=1),
                "end_date": today.replace(month=12, day=20),
                "registration_open": today - timedelta(days=60),
                "registration_close": today + timedelta(days=30),
                "add_deadline": today + timedelta(days=14),
                "drop_deadline": today + timedelta(days=21),
                "grade_submission_deadline": today.replace(month=12, day=31),
            },
        )

    def _seed_courses(self):
        self.stdout.write("Creating courses & offerings...")

        self.cs101, _ = Course.objects.get_or_create(
            institution=self.institution,
            code="CS101",
            defaults={
                "title": "Introduction to Programming",
                "description": "Fundamentals of programming using Python.",
                "credits": 3,
                "level": "undergraduate",
                "department": self.department,
                "grading_scale": self.scale,
            },
        )

        self.cs201, _ = Course.objects.get_or_create(
            institution=self.institution,
            code="CS201",
            defaults={
                "title": "Data Structures",
                "description": "Linked lists, trees, graphs, and algorithms.",
                "credits": 4,
                "level": "undergraduate",
                "department": self.department,
                "grading_scale": self.scale,
            },
        )

        self.math101, _ = Course.objects.get_or_create(
            institution=self.institution,
            code="MATH101",
            defaults={
                "title": "Calculus I",
                "description": "Limits, derivatives, and integrals.",
                "credits": 3,
                "level": "undergraduate",
                "department": self.department,
                "grading_scale": self.scale,
            },
        )

        # Offerings in the current term
        self.offering_cs101 = self._make_offering(self.cs101, "01", self.instructor)
        self.offering_cs201 = self._make_offering(self.cs201, "01", self.instructor)
        self.offering_math101 = self._make_offering(self.math101, "01", self.instructor)

        # A module per course
        for course, title in [
            (self.cs101, "Python Basics"),
            (self.cs201, "Linked Lists"),
            (self.math101, "Limits and Continuity"),
        ]:
            CourseModule.objects.get_or_create(
                course=course,
                title=title,
                defaults={"order": 1, "is_published": True},
            )

    def _make_offering(self, course, section, instructor):
        offering, _ = CourseOffering.objects.get_or_create(
            course=course,
            term=self.term,
            section=section,
            defaults={
                "instructor": instructor,
                "status": "open",
                "capacity": 30,
                "schedule_days": "MWF",
                "schedule_start_time": "09:00",
                "schedule_end_time": "10:00",
                "location": f"Room {course.code}-{section}",
            },
        )
        return offering

    def _seed_enrollments(self):
        self.stdout.write("Creating enrollments...")

        for student, offering in [
            (self.student1, self.offering_cs101),
            (self.student1, self.offering_cs201),
            (self.student1, self.offering_math101),
            (self.student2, self.offering_cs101),
            (self.student2, self.offering_math101),
        ]:
            Enrollment.objects.get_or_create(
                student=student,
                course_offering=offering,
                defaults={"status": "active", "enrollment_source": "seed"},
            )

    def _seed_assessments_and_scores(self):
        self.stdout.write("Creating assessments & scores...")

        for offering in [self.offering_cs101, self.offering_cs201, self.offering_math101]:
            components = [
                ("Homework", 40, "30.00"),
                ("Midterm Exam", 100, "30.00"),
                ("Final Exam", 100, "40.00"),
            ]
            for i, (name, max_score, weight) in enumerate(components):
                comp, _ = AssessmentComponent.objects.get_or_create(
                    course_offering=offering,
                    name=name,
                    defaults={
                        "max_score": Decimal(max_score),
                        "weight": Decimal(weight),
                        "order": i,
                    },
                )

        # Enter scores for student1 in CS101
        cs101_comps = AssessmentComponent.objects.filter(
            course_offering=self.offering_cs101,
        ).order_by("order")

        scores_to_create = [
            (self.student1, cs101_comps[0], Decimal("35"), "graded"),   # Homework: 35/40 = 87.5%
            (self.student1, cs101_comps[1], Decimal("82"), "graded"),   # Midterm: 82/100
            (self.student1, cs101_comps[2], Decimal("88"), "graded"),   # Final: 88/100
            (self.student2, cs101_comps[0], Decimal("30"), "graded"),
            (self.student2, cs101_comps[1], Decimal("75"), "graded"),
            (self.student2, cs101_comps[2], Decimal("80"), "graded"),
        ]

        for student, comp, score, status in scores_to_create:
            s, created = ScoreEntry.objects.get_or_create(
                student=student,
                component=comp,
                defaults={
                    "earned_score": score,
                    "status": status,
                    "graded_by": self.instructor,
                    "graded_at": timezone.now(),
                },
            )

    @staticmethod
    def _serialize_breakdown(breakdown):
        """Convert Decimal values to strings for JSONField storage."""
        return _serialize_for_json(breakdown)

    def _seed_grades(self):
        self.stdout.write("Creating grade records...")

        # Calculate grades for student1 in CS101
        from academic.models.gradebook import GradeCalculator
        raw1 = GradeCalculator.from_scores_for_student(
            course_offering_id=self.offering_cs101.id,
            student_id=self.student1.id,
        )
        result1 = _serialize_for_json(raw1)

        grade1 = GradeRecord.objects.create(
            student=self.student1,
            course_offering=self.offering_cs101,
            total_score=raw1["total"],
            letter_grade="B+",
            state="draft",
            version=1,
            calculation_breakdown=result1,
        )
        grade1.publish(published_by=self.admin_user, grading_scale=self.scale)

        raw2 = GradeCalculator.from_scores_for_student(
            course_offering_id=self.offering_cs101.id,
            student_id=self.student2.id,
        )
        result2 = _serialize_for_json(raw2)
        grade2 = GradeRecord.objects.create(
            student=self.student2,
            course_offering=self.offering_cs101,
            total_score=raw2["total"],
            letter_grade="B",
            state="draft",
            version=1,
            calculation_breakdown=result2,
        )
        grade2.publish(published_by=self.admin_user, grading_scale=self.scale)

    def _print_summary(self):
        sep = "-" * 60
        self.stdout.write("")
        self.stdout.write(sep)
        self.stdout.write("Seed Data Summary")
        self.stdout.write(sep)
        self.stdout.write(f"  Institution:  {self.institution.name}")
        self.stdout.write(f"  Department:   {self.department.code} - {self.department.name}")
        self.stdout.write(f"  Program:      {self.program.code} - {self.program.name}")
        self.stdout.write(f"  Grading:      {self.scale.name} ({GradePoint.objects.filter(grading_scale=self.scale).count()} grade points)")
        self.stdout.write(f"  Session:      {self.session.name}")
        self.stdout.write(f"  Term:         {self.term.name} ({self.term.start_date} - {self.term.end_date})")
        self.stdout.write(f"  Courses:      {Course.objects.count()}")
        self.stdout.write(f"  Offerings:    {CourseOffering.objects.count()}")
        self.stdout.write(f"  Users:        {CustomUser.objects.filter(is_global_user=False).count()}")
        self.stdout.write(f"  Enrollments:  {Enrollment.objects.count()}")
        self.stdout.write(f"  Assessments:  {AssessmentComponent.objects.count()}")
        self.stdout.write(f"  Scores:       {ScoreEntry.objects.count()}")
        self.stdout.write(f"  Grades:       {GradeRecord.objects.count()}")
        self.stdout.write("")
        self.stdout.write("Test accounts (password shown in parentheses):")
        self.stdout.write(f"  admin@aviato.test         (admin123)")
        self.stdout.write(f"  instructor@aviato.test    (instructor123)")
        self.stdout.write(f"  instructor2@aviato.test   (instructor123)")
        self.stdout.write(f"  student1@aviato.test      (student123)")
        self.stdout.write(f"  student2@aviato.test      (student123)")
        self.stdout.write(f"  registrar@aviato.test     (registrar123)")
        self.stdout.write(f"  observer@aviato.test      (observer123)")
        self.stdout.write(sep)
