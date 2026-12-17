"""
Seed a tenant schema with sample academic data for testing.

Usage:
    python manage.py seed_tenant_data --schema=test

Creates: institution, department, program, grading scale + grade points,
academic session + terms, courses with offerings, users (admin, instructor,
student), enrollments, assessment components with scores, and published
grade records.
"""

import datetime
import hashlib
import uuid
from datetime import date, time, timedelta
from decimal import Decimal

from django.core.management.base import BaseCommand
from django.db import connection, transaction
from django.utils import timezone

from accounts.models import CustomUser

# Phase 3 Sprint 18 — AI operations.
from ai.models import AIDataPolicy, AIInvocationLog, AIUsageLog, FeatureFlag
from ai.ops_models import (
    AIBudget,
    AIBudgetAlert,
    AIContentDraft,
    AIDraftEvent,
    AIFeatureRoute,
    AIIncident,
    TutorConversation,
    TutorMessage,
)
from aviation.certificate_models import (
    Certificate,
    CertificateRun,
    CertificateSigningIdentity,
    CertificateStageEvent,
    CertificateTemplate,
    ExaminerResult,
)
from aviation.licensing_models import (
    ComplianceRequirement,
    MedicalCertificate,
    PilotLicense,
    RequirementEvidence,
    TypeRating,
)
from aviation.models import (
    AircraftType,
    AircraftTypeCertificate,
    Competency,
    CompetencyAssessment,
    CompetencyFramework,
    CompetencyScale,
    CompetencyScaleLevel,
    DutyTimePolicy,
    FlightLogEntry,
    InstructorEndorsement,
    ObservableBehaviour,
    ProgressionRecord,
    ResourceBooking,
    StageWaiver,
    Syllabus,
    SyllabusVersion,
    TrainingCheck,
    TrainingStage,
)
from aviation.qms_models import (
    ComplianceAudit,
    ComplianceFinding,
    CorrectiveAction,
    SafetyRiskEntry,
)
from aviation.simulator_models import (
    Simulator,
    SimulatorMaintenance,
    SimulatorSession,
)
from core_platform.dev_credentials import display_lines, set_dev_password
from lti.models import (
    Lti_oidc_state,
    LtiDeployment,
    LtiLaunchRecord,
    LtiLineItem,
    LtiResourceLink,
    LtiTool,
)
from lti.models_live import (
    LiveAttendance,
    LiveProvider,
    LiveRecording,
    LiveSession,
)
from operations.classroom_models import Classroom, ClassroomBooking
from operations.instructor_models import (
    ClassroomInstructorAssignment,
    InstructorAbsence,
    InstructorAvailabilityWindow,
)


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
    AcademicSession,
    AssessmentComponent,
    ContentItem,
    Course,
    CourseModule,
    CourseOffering,
    Department,
    Enrollment,
    GradePoint,
    GradeRecord,
    GradingScale,
    Institution,
    Program,
    ScoreEntry,
    Term,
)


class Command(BaseCommand):
    help = __doc__

    def add_arguments(self, parser):
        parser.add_argument(
            "--clean",
            action="store_true",
            help="Delete existing data before seeding",
        )

    def handle(self, *args, **options):
        clean = options["clean"]

        if clean:
            self._clean()

        with transaction.atomic():
            self._seed_institution()
            self._seed_grading_scale()
            self._seed_users()
            self._seed_session_and_term()
            self._seed_courses()
            self._seed_enrollments()
            self._seed_teaching_assignments()
            self._seed_assessments_and_scores()
            self._seed_grades()
            self._seed_aviation()
            self._seed_compliance()
            self._seed_ai_governance()
            self._seed_classrooms()
            self._seed_instructors()
            self._seed_simulators()
            self._seed_certificates()
            self._seed_live_sessions()
            self._seed_ai_operations()
            self._seed_collaboration()
            self._seed_standards()
            self._seed_mcp()
            self._seed_sprint24()

        self.stdout.write(self.style.SUCCESS("\nSeed complete!"))
        self._print_summary()

    def _clean(self):
        self.stdout.write("Cleaning existing data...")
        # Imported here, not at module scope: `collaboration` and `standards`
        # are tenant apps and the command is imported during app loading.
        #
        # These two imports were **missing** until Sprint 20 found it. Every
        # Sprint 19 and 20 model was appended to the list below with no
        # corresponding import, so `--clean` raised `NameError` on the first
        # name and the entire teardown path had never executed. Nothing
        # exercised it: the seed is normally run without `--clean`, and no test
        # calls it. A dead code path is not a slow code path.
        from collaboration.models import (  # noqa: F401
            CalendarSubscription,
            Conversation,
            ConversationParticipant,
            Mention,
            NotificationPreference,
            Post,
            PushDelivery,
            PushDevice,
            WikiRevision,
        )
        from standards.models import (  # noqa: F401
            ToolConnector,
            ToolConnectorLink,
        )

        models = [
            # Phase 3 Sprint 18: tutor messages hang off a conversation, draft
            # events off a draft, and spend rows off the model — all of which
            # point at courses and users, so they go first.
            # Phase 4 Sprint 19: pushes hang off devices, which hang off
            # users; mentions off posts and revisions off conversations.
            PushDelivery,
            PushDevice,
            NotificationPreference,
            Mention,
            Post,
            WikiRevision,
            ConversationParticipant,
            Conversation,
            CalendarSubscription,
            # Phase 4 Sprint 20: a link hangs off a connector, which hangs off
            # nothing else, so both go before courses do.
            ToolConnectorLink,
            ToolConnector,
            AIDraftEvent,
            TutorMessage,
            TutorConversation,
            AIContentDraft,
            AIBudgetAlert,
            AIBudget,
            AIIncident,
            AIFeatureRoute,
            AIUsageLog,
            # Phase 3 Sprint 17: attendance and recordings hang off a
            # session, which hangs off an offering.
            LiveAttendance,
            LiveRecording,
            LiveSession,
            LiveProvider,
            LtiDeployment,
            LtiTool,
            Lti_oidc_state,
            LtiLaunchRecord,
            LtiResourceLink,
            LtiLineItem,
            # Phase 3 Sprint 16: a certificate hangs off a run, a run off an
            # enrollment, and the signature off an institution, so the whole
            # lifecycle goes before anything it points at.
            CertificateStageEvent,
            Certificate,
            ExaminerResult,
            CertificateSigningIdentity,
            CertificateRun,
            CertificateTemplate,
            # Phase 3 Sprint 15: logged sessions hang off bookings and the
            # training record, so they go first.
            SimulatorSession,
            SimulatorMaintenance,
            Simulator,
            # Phase 3 Sprint 14: staffing hangs off bookings and absences off
            # users; Sprint 13: bookings hang off classrooms. All of it goes
            # before the institution.
            ClassroomInstructorAssignment,
            InstructorAbsence,
            InstructorAvailabilityWindow,
            ClassroomBooking,
            Classroom,
            # Phase 2 Sprint 12: the AI invocation log is append-only, so
            # it is cleared with SQL rather than through the ORM.
            # Sprint 11: compliance rows hang off users and aircraft
            # types, so they go first, then the Sprint 10 scheduling
            # rows and the aviation program spine.
            RequirementEvidence,
            ComplianceRequirement,
            CorrectiveAction,
            ComplianceFinding,
            ComplianceAudit,
            SafetyRiskEntry,
            TypeRating,
            MedicalCertificate,
            PilotLicense,
            ResourceBooking,
            DutyTimePolicy,
            CompetencyAssessment,
            ObservableBehaviour,
            Competency,
            CompetencyScaleLevel,
            CompetencyScale,
            CompetencyFramework,
            InstructorEndorsement,
            TrainingCheck,
            FlightLogEntry,
            AircraftTypeCertificate,
            AircraftType,
            ProgressionRecord,
            StageWaiver,
            TrainingStage,
            SyllabusVersion,
            Syllabus,
            GradeRecord,
            ScoreEntry,
            AssessmentComponent,
            Enrollment,
            CourseOffering,
            CourseModule,
            ContentItem,
            Course,
            Term,
            AcademicSession,
            GradePoint,
            GradingScale,
            Program,
            Department,
            Institution,
        ]
        for model in models:
            model.objects.all().delete()
        with connection.cursor() as cursor:
            cursor.execute("DELETE FROM ai_invocation_log")
        AIDataPolicy.objects.all().delete()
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
                "role": "institution_admin",
                "is_staff": True,
                "is_active": True,
                "phone_number": "+254700000001",
            },
        )
        set_dev_password(self.admin_user)
        self.admin_user.save()

        # ── aviatolms.com accounts (Playwright test contract, see TEST_FINDINGS.md §6) ──
        # Platform superuser — the login start-dev.bat has always advertised.
        # It belongs to no tenant, so it is created here rather than with a
        # tenant roster.
        self.platform_superadmin, _ = CustomUser.objects.update_or_create(
            email="superadmin@aviato.test",
            defaults={
                "first_name": "Super",
                "last_name": "Admin",
                "role": "platform_admin",
                "is_staff": True,
                "is_superuser": True,
                "is_active": True,
            },
        )
        set_dev_password(self.platform_superadmin)
        self.platform_superadmin.save()

        self._seed_aviatolms_accounts()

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
        set_dev_password(self.instructor)
        self.instructor.save()

        # The chief flight instructor (Part VII training oversight). The code
        # paths for this role existed from Sprint 11, but no seed user ever
        # exercised them — and Sprint 14's board is most useful when there is
        # one person an operations coordinator can fall back on outside
        # normal teaching hours.
        self.cfi, _ = CustomUser.objects.update_or_create(
            email="cfi@aviato.test",
            defaults={
                "staff_id": "CFI001",
                "first_name": "Casey",
                "last_name": "Flight",
                "role": "chief_flight_instructor",
                "is_staff": True,
                "is_active": True,
                "phone_number": "+254700000021",
            },
        )
        set_dev_password(self.cfi)
        self.cfi.save()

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
        set_dev_password(self.student1)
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
        set_dev_password(self.student2)
        self.student2.save()

        self.registrar, _ = CustomUser.objects.update_or_create(
            email="registrar@aviato.test",
            defaults={
                "staff_id": "REG001",
                "first_name": "Emily",
                "last_name": "Registrar",
                # `registrar` retired into `transcript_officer` (Part VII).
                "role": "transcript_officer",
                "is_staff": True,
                "is_active": True,
                "phone_number": "+254700000005",
            },
        )
        set_dev_password(self.registrar)
        self.registrar.save()

        self.observer, _ = CustomUser.objects.update_or_create(
            email="observer@aviato.test",
            defaults={
                "staff_id": "OBS001",
                "first_name": "Frank",
                "last_name": "Observer",
                # `observer` retired into `guest` (read-only floor).
                "role": "guest",
                "is_active": True,
                "phone_number": "+254700000006",
            },
        )
        set_dev_password(self.observer)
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
        set_dev_password(self.instructor2)
        self.instructor2.save()

        # Training Coordinator — the Part VII owner of schedules. Added in
        # Phase 2 Sprint 10 so the scheduling surface can be exercised as
        # the dispatcher role, not only as an admin.
        self.coordinator, _ = CustomUser.objects.update_or_create(
            email="coordinator@aviato.test",
            defaults={
                "staff_id": "TRC001",
                "first_name": "Hana",
                "last_name": "Coordinator",
                "role": "training_coordinator",
                "is_staff": True,
                "is_active": True,
                "phone_number": "+254700000008",
            },
        )
        set_dev_password(self.coordinator)
        self.coordinator.save()

        # Authority inspector — the only role holding audit.export, i.e.
        # the person who may actually take an audit package out of the
        # building (Phase 2 Sprint 12).
        self.auditor, _ = CustomUser.objects.update_or_create(
            email="auditor@aviato.test",
            defaults={
                "staff_id": "AUD001",
                "first_name": "Avery",
                "last_name": "Inspector",
                "role": "platform_admin",
                "is_staff": True,
                "is_active": True,
                "phone_number": "+254700000019",
            },
        )
        set_dev_password(self.auditor)
        self.auditor.save()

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

        # ── Course 3 for the staff-panel / course-detail specs ────────────────
        self.cs3, _ = Course.objects.get_or_create(
            institution=self.institution,
            code="CS301",
            defaults={
                "title": "Introduction to Localization",
                "description": "Localization fundamentals and tooling.",
                "credits": 3,
                "level": "undergraduate",
                "department": self.department,
                "grading_scale": self.scale,
            },
        )
        self.offering_cs3 = self._make_offering(self.cs3, "01", self.uicheck_instructor)

        # One list of every offering this seed creates. `_seed_teaching_assignments`
        # uses it to scope the stale-row cleanup, so adding a seeded offering
        # here is enough to extend the cleanup to it.
        self.seeded_offerings = [
            self.offering_cs101,
            self.offering_cs201,
            self.offering_math101,
            self.offering_cs3,
        ]

        # A module per course
        for course, title, order in [
            (self.cs101, "Python Basics", 1),
            (self.cs101, "Advanced Topics", 2),
            (self.cs201, "Linked Lists", 1),
            (self.math101, "Limits and Continuity", 1),
            (self.cs3, "Plugin Surfaces Module", 1),
        ]:
            CourseModule.objects.get_or_create(
                course=course,
                title=title,
                defaults={"order": order, "is_published": True},
            )

        # Content item for the plugin-surfaces spec (uicheck_instructor teaches cs3).
        cs3_module = CourseModule.objects.get(course=self.cs3, title="Plugin Surfaces Module")
        ContentItem.objects.get_or_create(
            module=cs3_module,
            title="Plugin Surfaces Item",
            defaults={
                "content_type": "rich_text",
                "order": 1,
                "body": "Content for the plugin-surfaces spec.",
                "is_published": True,
            },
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
        # `instructor` is a create-only default, so an existing offering keeps
        # its first instructor. Offering staff, and therefore who may post in
        # the offering's conversations, is resolved from this field: backfill it.
        if instructor and offering.instructor_id != instructor.pk:
            offering.instructor = instructor
            offering.save(update_fields=["instructor", "updated_at"])
        return offering

    def _make_enrollment(self, student, offering, status="active"):
        enrollment, _ = Enrollment.objects.get_or_create(
            student=student,
            course_offering=offering,
            defaults={"status": status, "enrollment_source": "seed"},
        )
        # `status` is a create-only default, so an existing enrollment keeps
        # whatever status the last run — or a demo of drop/completion — left on
        # it. Learner access is resolved from `status="active"`
        # (academic.services.course_access), so a dropped row silently closes
        # the course to its student. Backfill it, as `_make_offering` does.
        if enrollment.status != status:
            enrollment.status = status
            enrollment.save(update_fields=["status", "updated_at"])
        return enrollment

    def _seed_enrollments(self):
        self.stdout.write("Creating enrollments...")

        for student, offering in [
            (self.student1, self.offering_cs101),
            (self.student1, self.offering_cs201),
            (self.student1, self.offering_math101),
            (self.student2, self.offering_cs101),
            (self.student2, self.offering_math101),
            (self.student2, self.offering_cs201),
            # Not used by the certificate walk, so its status is exactly what
            # `_make_enrollment` leaves: a reseed backfill is observable here.
            (self.student2, self.offering_cs3),
        ]:
            self._make_enrollment(student, offering)

    def _seed_teaching_assignments(self):
        """Course-level roles (docs/role_extract_for_reference.txt Part III).

        These are what open a course's content page for staff: access is
        resolved per course by academic.services.course_access, so without
        assignment rows only an offering's single primary instructor would
        reach their courses. Seeding a builder, a grader and a TA also makes
        the two-layer model visible in the demo: student1 is a Student in
        CS101 but a Teaching Assistant in CS201, so the Control Panel shows
        in one course and not the other.
        """
        self.stdout.write("Creating teaching assignments...")
        from academic.models.teaching import TeachingAssignment

        # (user, offering, role). `instructor` rows are skipped for a
        # user who is already that offering's primary instructor — the
        # model's clean() rejects the duplicate.
        wanted = [
            (self.instructor2, self.offering_cs201, "course_builder"),
            (self.instructor2, self.offering_math101, "grader"),
            (self.student1, self.offering_cs201, "ta"),
            (self.uicheck_instructor, self.offering_cs3, "course_builder"),
        ]
        kept = []
        for user, offering, role in wanted:
            assignment, created = TeachingAssignment.objects.get_or_create(
                offering=offering,
                user=user,
                defaults={"role": role},
            )
            # `role` is a create-only default, so an existing row keeps the role
            # it was given first. Course access is resolved from that role
            # (academic.services.course_access), so a role left over from an
            # earlier seed — or changed in a demo of the picker — grants rights
            # this seed never gives: backfill it, as `_make_offering` does.
            if not created and assignment.role != role:
                assignment.role = role
                assignment.save(update_fields=["role"])
            kept.append(assignment.pk)

        # The seed is the authority for the offerings it creates. A row it no
        # longer lists would keep granting a course role (a TA row left behind,
        # say) that the demo is supposed to have dropped. Deleting is scoped to
        # those offerings — CS101 included, since it is seeded with no extra role
        # and a row left on it is just as stale — so an assignment on any other
        # offering is left alone.
        TeachingAssignment.objects.filter(
            offering__in=self.seeded_offerings,
        ).exclude(pk__in=kept).delete()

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
            (self.student1, cs101_comps[0], Decimal("35"), "graded"),  # Homework: 35/40 = 87.5%
            (self.student1, cs101_comps[1], Decimal("82"), "graded"),  # Midterm: 82/100
            (self.student1, cs101_comps[2], Decimal("88"), "graded"),  # Final: 88/100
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

        # Idempotent: everything above uses get_or_create, so re-running
        # `seed_tenant_data` (without --clean) must not trip GradeRecord's
        # unique_together (student, course_offering, version). Existing
        # records are left as-is — published grades are immutable history.
        from academic.models.gradebook import GradeCalculator

        for student, letter in [
            (self.student1, "B+"),
            (self.student2, "B"),
        ]:
            if GradeRecord.objects.filter(
                student=student,
                course_offering=self.offering_cs101,
                version=1,
            ).exists():
                self.stdout.write(f"  Grade record for {student.email} already exists — skipping.")
                continue

            raw = GradeCalculator.from_scores_for_student(
                course_offering_id=self.offering_cs101.id,
                student_id=student.id,
            )
            grade = GradeRecord.objects.create(
                student=student,
                course_offering=self.offering_cs101,
                total_score=raw["total"],
                letter_grade=letter,
                state="draft",
                version=1,
                calculation_breakdown=_serialize_for_json(raw),
            )
            grade.publish(published_by=self.admin_user, grading_scale=self.scale)

    def _seed_aviation(self):
        """Phase 2 Sprint 10 — a schedule a dispatcher can actually work.

        A PPL syllabus with two stages, three aircraft types, type
        certificates for the pilots, an EASA-flavoured duty policy, a week
        of flown hours and three bookings (today, tomorrow, cancelled) so
        the Scheduling page opens with a real picture — including a
        student whose day-hours are already over the warn threshold.
        """
        from django.utils import timezone

        from aviation.models import (
            AircraftType,
            AircraftTypeCertificate,
            DutyTimePolicy,
            FlightLogEntry,
            ResourceBooking,
            Syllabus,
            SyllabusVersion,
            TrainingStage,
        )

        self.stdout.write("Creating aviation program & schedule...")

        syllabus, _ = Syllabus.objects.get_or_create(
            institution=self.institution,
            code="PPL",
            defaults={
                "title": "Private Pilot Licence (PPL(A))",
                "description": "EASA Part-FCL integrated course.",
                "authority": "easa",
                "created_by": self.coordinator,
            },
        )
        SyllabusVersion.objects.get_or_create(
            syllabus=syllabus,
            version_number=1,
            defaults={
                "state": "published",
                "effective_from": date(date.today().year, 1, 1),
                "content": {"dual_hours": 45, "solo_hours": 10},
                "approved_by": self.admin_user,
                "published_at": timezone.now(),
            },
        )
        stage_1, _ = TrainingStage.objects.get_or_create(
            syllabus=syllabus,
            code="S1",
            defaults={"title": "Primary flight training", "order": 1},
        )
        stage_2, _ = TrainingStage.objects.get_or_create(
            syllabus=syllabus,
            code="S2",
            defaults={"title": "Navigation & instrument skills", "order": 2},
        )
        stage_2.prerequisites.add(stage_1)

        types = {}
        for code, model_name, sim_only in (
            ("C172", "Cessna 172 Skyhawk", False),
            ("PA28", "Piper PA-28 Cherokee", False),
            ("FNPT-II", "CAE FNPT II", True),
        ):
            aircraft, _ = AircraftType.objects.get_or_create(
                institution=self.institution,
                code=code,
                defaults={
                    "manufacturer": code.split("-")[0],
                    "model": model_name,
                    "simulator_only": sim_only,
                },
            )
            types[code] = aircraft

        pilots = [self.student1, self.student2]
        instructors = [self.instructor, self.instructor2]
        issued = date.today() - timedelta(days=400)
        for pilot in pilots + instructors:
            for code in ("C172", "PA28"):
                AircraftTypeCertificate.objects.get_or_create(
                    pilot=pilot,
                    aircraft_type=types[code],
                    defaults={"issued_on": issued, "reference": f"TCR-{pilot.id}"},
                )

        DutyTimePolicy.objects.update_or_create(
            institution=self.institution,
            name="EASA training base",
            defaults={
                "authority": "easa",
                "max_flight_hours_day": Decimal("8.00"),
                "max_flight_hours_week": Decimal("35.00"),
                "max_consecutive_days": 6,
                "warn_at_percent": 80,
                "hard_block": True,
                "is_active": True,
                "created_by": self.admin_user,
            },
        )

        # Flown hours: student1 is deep into today (warning territory),
        # student2 has a light recent week.
        today = timezone.localdate()
        plan = [
            (self.student1, self.instructor, types["C172"], "flight", 180, 0),
            (self.student1, self.instructor, types["C172"], "flight", 150, 0),
            (self.student1, self.instructor, types["FNPT-II"], "simulator", 120, 1),
            (self.student1, None, types["PA28"], "flight", 120, 3),
            (self.student2, self.instructor2, types["PA28"], "flight", 90, 0),
            (self.student2, self.instructor2, types["FNPT-II"], "simulator", 120, 2),
        ]
        for student, instructor, aircraft, kind, minutes, days_ago in plan:
            when = today - timedelta(days=days_ago)
            FlightLogEntry.objects.get_or_create(
                student=student,
                aircraft_type=aircraft,
                kind=kind,
                date=when,
                duration_minutes=minutes,
                defaults={
                    "instructor": instructor,
                    "role": "dual" if instructor else "pic",
                    "scenario": "Training sortie",
                    "source": "manual",
                    "created_by": instructor or student,
                },
            )

        def _slot(day_offset, hour, minutes=90):
            start = timezone.make_aware(
                datetime.datetime.combine(
                    today + timedelta(days=day_offset),
                    datetime.time(hour, 0),
                )
            )
            return start, start + timedelta(minutes=minutes)

        seed_bookings = [
            (
                0,
                14,
                120,
                "flight",
                "C172",
                self.student1,
                self.instructor,
                "Navigation — sector 4",
                "scheduled",
            ),
            (
                1,
                9,
                90,
                "simulator",
                "FNPT-II",
                self.student2,
                self.instructor2,
                "Instrument intro (FNPT)",
                "scheduled",
            ),
            (
                2,
                10,
                60,
                "ground",
                None,
                self.student2,
                self.instructor,
                "Pre-flight briefing",
                "cancelled",
            ),
        ]
        # Phase 3 Sprint 15: the unit each seeded booking actually occupies.
        # A "ground" briefing has no tail at all, which is correct.
        TAIL_FOR_KIND = {"flight": "C172", "simulator": "FNPT-02"}
        for (
            day_offset,
            hour,
            minutes,
            kind,
            code,
            student,
            instructor,
            purpose,
            status,
        ) in seed_bookings:
            start, end = _slot(day_offset, hour, minutes)
            aircraft = types[code] if code else None
            ResourceBooking.objects.get_or_create(
                institution=self.institution,
                start_at=start,
                defaults={
                    "booking_type": kind,
                    "aircraft_type": aircraft,
                    # Phase 3 Sprint 15: a *simulator* booking now has to name
                    # a unit in the fleet registry. Leaving ``tail_number``
                    # blank made a phantom that the board could not account
                    # for, the logging form could not resolve, and the
                    # worklist offered with a blank unit. ``FNPT-02`` is the
                    # bay-1 FNPT that ``_seed_simulators`` creates below; the
                    # simulator timetable then reconciles this row away.
                    "tail_number": TAIL_FOR_KIND.get(kind, ""),
                    "student": student,
                    "instructor": instructor,
                    "end_at": end,
                    "purpose": purpose,
                    "status": status,
                    "created_by": self.coordinator,
                    "notes": "Seeded slot." if status == "cancelled" else "",
                },
            )

    def _seed_compliance(self):
        """Phase 2 Sprint 11 — a QMS with work actually in it.

        Three audits (closed, in progress, planned) with findings at
        different workflow stages, four safety risks across the risk
        bands, licences/medicals/ratings for the flying staff — one
        already expired so the currency tab has something to block on —
        and the Part-IS reference catalogue imported so coverage has
        real requirements to measure against.
        """
        from aviation.licensing_models import (
            ComplianceRequirement,
            MedicalCertificate,
            PilotLicense,
            RequirementEvidence,
            TypeRating,
        )
        from aviation.qms_models import (
            ComplianceAudit,
            ComplianceFinding,
            CorrectiveAction,
            SafetyRiskEntry,
        )
        from aviation.services.part_is import import_part_is

        self.stdout.write("Creating compliance records...")
        today = timezone.localdate()
        now = timezone.now()

        audit_running, _ = ComplianceAudit.objects.get_or_create(
            institution=self.institution,
            reference="AUD-2026-014",
            defaults={
                "title": "Annual SMS audit — flight ops & records",
                "tier": "tier2",
                "standard": "easa",
                "status": "in_progress",
                "scheduled_for": today - timedelta(days=30),
                "conducted_on": today - timedelta(days=20),
                "conducted_by": self.admin_user,
                "summary": "Three findings: one major on duty-time records.",
                "created_by": self.admin_user,
            },
        )
        audit_planned, _ = ComplianceAudit.objects.get_or_create(
            institution=self.institution,
            reference="AUD-2026-015",
            defaults={
                "title": "Part-IS information security audit",
                "tier": "tier2",
                "standard": "part_is",
                "status": "planned",
                "scheduled_for": today + timedelta(days=21),
                "summary": "Scheduled with the external assessor.",
                "created_by": self.coordinator,
            },
        )
        audit_closed, _ = ComplianceAudit.objects.get_or_create(
            institution=self.institution,
            reference="AUD-2025-021",
            defaults={
                "title": "Licensing & currency spot-check",
                "tier": "tier1",
                "standard": "internal",
                "status": "closed",
                "scheduled_for": today - timedelta(days=210),
                "conducted_on": today - timedelta(days=205),
                "conducted_by": self.coordinator,
                "summary": "Closed — one observation, no corrective action needed.",
                "closed_at": now - timedelta(days=200),
                "closed_by": self.admin_user,
                "created_by": self.coordinator,
            },
        )

        findings_spec = [
            # audit, code, title, severity, status, due offset, description
            (
                audit_running,
                "F-01",
                "Duty-time records incomplete for August",
                "major",
                "actioned",
                -5,
                "Nine sorties in the August log had no duty-day totals "
                "recorded, so the 8h/day limit could not be evidenced.",
            ),
            (
                audit_running,
                "F-02",
                "Simulator brief not filed before first session",
                "minor",
                "open",
                12,
                "FNPT-II briefings are recorded after the session rather than before it.",
            ),
            (
                audit_running,
                "F-03",
                "Hangar access list out of date",
                "observation",
                "closed",
                None,
                "Two leavers still held hangar access.",
            ),
            (
                audit_closed,
                "F-01",
                "One medical certificate scanned at low resolution",
                "observation",
                "closed",
                None,
                "Re-scanned and filed during the audit.",
            ),
        ]
        findings = {}
        for audit, code, title, severity, status, due, description in findings_spec:
            finding, _ = ComplianceFinding.objects.get_or_create(
                audit=audit,
                code=code,
                defaults={
                    "title": title,
                    "description": description,
                    "severity": severity,
                    "category": "records" if severity != "observation" else "access",
                    "due_on": (today + timedelta(days=due))
                    if due is not None
                    else today - timedelta(days=190),
                    "status": status,
                    "closed_at": now - timedelta(days=190) if status == "closed" else None,
                    "closed_by": self.admin_user if status == "closed" else None,
                    "created_by": audit.conducted_by or self.coordinator,
                },
            )
            findings[(audit.reference, code)] = finding

        major_finding = findings[(audit_running.reference, "F-01")]
        minor_finding = findings[(audit_running.reference, "F-02")]

        actions_spec = [
            # finding, title, owner, status, due offset, started offset
            (
                major_finding,
                "Back-fill duty totals and add a per-sortie prompt",
                self.instructor,
                "in_progress",
                9,
                -3,
            ),
            (
                minor_finding,
                "Move the FNPT briefing form into the booking flow",
                self.instructor2,
                "evidence_submitted",
                20,
                -12,
            ),
            (minor_finding, "Re-issue the simulator ops card", self.coordinator, "open", 34, None),
        ]
        for finding, title, owner, status, due, started in actions_spec:
            submitted = status == "evidence_submitted"
            CorrectiveAction.objects.get_or_create(
                finding=finding,
                title=title,
                defaults={
                    "owner": owner,
                    "description": "Seeded corrective action.",
                    "due_on": today + timedelta(days=due),
                    "status": status,
                    "started_at": now - timedelta(days=abs(started)) if started else None,
                    "submitted_at": now - timedelta(days=2) if submitted else None,
                    "evidence": (
                        [{"type": "document", "note": "Revised ops card v3"}] if submitted else []
                    ),
                    "verification_notes": (
                        "Checked against the booking screen." if submitted else ""
                    ),
                    "created_by": self.admin_user,
                },
            )

        risks_spec = [
            # reference, hazard, area, L, S, residual L, residual S, status
            (
                "RSK-001",
                "Duty-day overrun during intensive PPL blocks",
                "Flight ops",
                4,
                3,
                3,
                2,
                "mitigated",
            ),
            (
                "RSK-002",
                "Simulator session double-booked with an aircraft",
                "Simulator ops",
                3,
                4,
                2,
                3,
                "open",
            ),
            (
                "RSK-003",
                "Instructor unavailable for a booked dual slot",
                "Scheduling",
                4,
                2,
                3,
                2,
                "accepted",
            ),
            (
                "RSK-004",
                "Fuel state not recorded on returning aircraft",
                "Flight ops",
                2,
                4,
                1,
                3,
                "closed",
            ),
        ]
        for reference, hazard, area, l, s, rl, rs, status in risks_spec:
            owner = {
                "RSK-001": self.coordinator,
                "RSK-002": self.instructor,
                "RSK-003": self.admin_user,
                "RSK-004": self.instructor2,
            }[reference]
            SafetyRiskEntry.objects.get_or_create(
                institution=self.institution,
                reference=reference,
                defaults={
                    "hazard": hazard,
                    "description": "Raised in the safety meeting.",
                    "area": area,
                    "initial_likelihood": l,
                    "initial_severity": s,
                    "residual_likelihood": rl,
                    "residual_severity": rs,
                    "controls": "Documented control in place; reviewed quarterly.",
                    "owner": owner,
                    "status": status,
                    "identified_on": today - timedelta(days=60),
                    "review_due": today + timedelta(days=30),
                    "accepted_by": self.admin_user if status == "accepted" else None,
                    "accepted_at": now - timedelta(days=40) if status == "accepted" else None,
                    "closed_at": now - timedelta(days=5) if status == "closed" else None,
                    "closed_by": self.admin_user if status == "closed" else None,
                    "created_by": owner,
                },
            )

        types = {t.code: t for t in AircraftType.objects.all()}
        licences_spec = [
            # pilot, type, number, issued, expires
            (self.student1, "ppl", "DE.FCL.41201", -800, 420),
            (self.student2, "ppl", "DE.FCL.41202", -800, 18),
            (self.instructor, "instructor", "DE.FCL.95110", -2000, -12),
        ]
        for pilot, kind, number, issued_offset, expiry_offset in licences_spec:
            PilotLicense.objects.get_or_create(
                licence_number=number,
                defaults={
                    "pilot": pilot,
                    "licence_type": kind,
                    "country_issued": "DE",
                    "issued_on": today + timedelta(days=issued_offset),
                    "expires_on": today + timedelta(days=expiry_offset),
                    "authority": "easa",
                    "reference": f"LIC-{number}",
                    "recorded_by": self.admin_user,
                },
            )

        medicals_spec = [
            # pilot, class, number, expiry offset, restrictions
            (self.student1, "l1mc", "MED-88231", 300, ""),
            (self.student2, "l1mc", "MED-88232", 21, "Requires glasses."),
            (self.instructor, "l1mc", "MED-88010", 640, ""),
            (self.instructor2, "class1", "MED-87011", 120, ""),
        ]
        for pilot, klass, number, expiry_offset, restrictions in medicals_spec:
            MedicalCertificate.objects.get_or_create(
                certificate_number=number,
                defaults={
                    "pilot": pilot,
                    "medical_class": klass,
                    "issued_on": today - timedelta(days=365),
                    "expires_on": today + timedelta(days=expiry_offset),
                    "authority": "easa",
                    "reference": number,
                    "restrictions": restrictions,
                    "recorded_by": self.admin_user,
                },
            )

        ratings_spec = [
            # pilot, aircraft code, expiry offset, proficiency due offset
            (self.student1, "C172", 400, 25),
            (self.student2, "PA28", 400, 180),
            (self.instructor, "C172", 400, 200),
        ]
        for pilot, code, expiry_offset, proficiency in ratings_spec:
            aircraft = types.get(code)
            if aircraft is None:
                continue
            TypeRating.objects.get_or_create(
                pilot=pilot,
                aircraft_type=aircraft,
                defaults={
                    "issued_on": today + timedelta(days=-400),
                    "expires_on": today + timedelta(days=expiry_offset),
                    "authority": "easa",
                    "rating_reference": f"TR-{code}-{pilot.id}",
                    "proficiency_check_due": today + timedelta(days=proficiency),
                    "check_reference": f"PPC-{code}-{pilot.id}",
                    "recorded_by": self.admin_user,
                },
            )

        imported = import_part_is(authority="part_is", actor=self.coordinator)
        self.stdout.write(
            f"  Part-IS catalogue: {imported['created']} created, {imported['updated']} updated."
        )
        requirements = {
            r.code: r for r in ComplianceRequirement.objects.filter(authority="part_is")
        }
        evidence_spec = [
            # code, source type, source id, note
            ("IS.A.1.2", "audit", audit_closed.reference, "Closed audit demonstrates the control."),
            ("IS.A.2.1", "policy", "OPS-SEC-01", "Information security policy, section 4."),
            ("IS.A.3.1", "training", "TRN-AWARE-2026", "Staff awareness training completed."),
        ]
        for code, source_type, source_id, note in evidence_spec:
            requirement = requirements.get(code)
            if requirement is None:
                continue
            RequirementEvidence.objects.get_or_create(
                requirement=requirement,
                source_type=source_type,
                defaults={
                    "source_id": source_id,
                    "note": note,
                    "verified_by": self.admin_user,
                    "verified_on": today - timedelta(days=40),
                    "recorded_by": self.coordinator,
                },
            )

    def _seed_ai_governance(self):
        """Phase 2 Sprint 12 — a tenant that takes its AI data rules seriously.

        A data policy (local + EU inference, redaction and zero retention
        on) plus a short invocation history: two self-hosted calls, one
        hosted call, one refusal by the region rule and one PII-heavy
        prompt, so the log screen has something honest to show.
        """
        from ai.audit import record_invocation
        from ai.models import AIDataPolicy

        self.stdout.write("Creating AI governance records...")

        policy, created = AIDataPolicy.objects.get_or_create(
            institution=None,
            defaults={
                "allowed_regions": ["local", "eu"],
                "self_hosted_only": False,
                "redact_pii": True,
                "zero_retention": True,
                "updated_by": self.admin_user,
            },
        )
        self.stdout.write(
            f"  AI data policy: {'created' if created else 'kept'} "
            f"(regions={', '.join(policy.regions) or 'none'})"
        )

        if AIInvocationLog.objects.exists():
            return

        rows = [
            # feature, provider, model, region, status, tokens, redactions
            (
                "writing_scoring",
                "ollama",
                "llama3.1",
                "local",
                "completed",
                (1420, 260),
                {"redactions": [{"label": "email", "count": 1}], "total": 1},
            ),
            (
                "grammar_analysis",
                "ollama",
                "mistral-nemo",
                "local",
                "completed",
                (860, 140),
                {"redactions": [], "total": 0},
            ),
            (
                "writing_feedback",
                "vllm",
                "qwen2.5-14b-instruct",
                "local",
                "completed",
                (2310, 415),
                {
                    "redactions": [
                        {"label": "phone", "count": 2},
                        {"label": "national_id", "count": 1},
                    ],
                    "total": 3,
                },
            ),
            (
                "essay_generation",
                "openai",
                "gpt-4o",
                "us",
                "completed",
                (1180, 520),
                {"redactions": [], "total": 0},
            ),
            (
                "pronunciation_assessment",
                "openai",
                "gpt-4o",
                "us",
                "refused",
                (0, 0),
                {"redactions": [], "total": 0},
            ),
            (
                "fluency_analysis",
                "lmstudio",
                "local-instruct",
                "local",
                "failed",
                (0, 0),
                {"redactions": [], "total": 0},
            ),
        ]
        seed = f"seed-{uuid.uuid4().hex[:12]}"
        for index, (feature, provider, model, region, status, tokens, redactions) in enumerate(
            rows
        ):
            record_invocation(
                actor=self.instructor,
                institution=self.institution,
                feature=feature,
                provider=provider,
                model=model,
                region=region,
                self_hosted=region == "local",
                zero_retention=True,
                redactions=redactions,
                prompt_hash=hashlib.sha256(f"{seed}-prompt-{index}".encode()).hexdigest(),
                input_hash=hashlib.sha256(f"{seed}-input-{index}".encode()).hexdigest(),
                output_hash=hashlib.sha256(f"{seed}-output-{index}".encode()).hexdigest(),
                input_tokens=tokens[0],
                output_tokens=tokens[1],
                latency_ms=600 + index * 140,
                cost=Decimal("0") if region == "local" else Decimal("0.0042"),
                status=status,
                request_id=f"seed-{index}",
                error=(
                    "Provider 'openai' runs in region 'us', which this "
                    "tenant's data-residency policy does not allow."
                    if status == "refused"
                    else (
                        "Local server returned 503 — model loading." if status == "failed" else ""
                    )
                ),
            )

    def _seed_classrooms(self):
        """Phase 3 Sprint 13 — a real classroom estate with a real week in it.

        Rooms span the shapes the model distinguishes: a big lecture hall, a
        seminar room that is deliberately too small for a cohort (so the
        capacity refusal is visible in the demo), an accessible teaching room,
        a hybrid room and a virtual studio. Sessions fill tomorrow and the
        week after, all through ``create_booking`` so the demo data obeys the
        same conflict rules the API enforces — a seed that faked its way past
        the guard would teach the wrong thing.
        """
        from operations.classroom_models import Classroom, ClassroomBooking
        from operations.services.classrooms import BookingConflict, create_booking

        institution = Institution.objects.first()
        if institution is None:
            self.stdout.write(self.style.WARNING("  (no institution — skipping classrooms)"))
            return

        rooms = [
            {
                "code": "B-101",
                "name": "Lecture Hall A",
                "room_type": "physical",
                "location": "Building B · ground floor",
                "capacity": 120,
                "equipment": ["projector", "whiteboard", "hearing_loop"],
                "accessibility_features": ["wheelchair_ramp", "accessible_desk"],
            },
            {
                "code": "B-204",
                "name": "Seminar Room",
                "room_type": "physical",
                "location": "Building B · first floor",
                "capacity": 12,
                "equipment": ["whiteboard"],
                "accessibility_features": [],
            },
            {
                "code": "C-301",
                "name": "Accessible Teaching Room",
                "room_type": "physical",
                "location": "Building C · ground floor",
                "capacity": 30,
                "equipment": ["projector", "accessible_desk"],
                "accessibility_features": [
                    "wheelchair_ramp",
                    "accessible_toilet",
                    "induction_loop",
                ],
            },
            {
                "code": "H-002",
                "name": "Hybrid Studio",
                "room_type": "hybrid",
                "location": "Building H · second floor",
                "capacity": 40,
                "equipment": ["projector", "streaming_rig", "conference_mic"],
                "accessibility_features": ["captions", "accessible_desk"],
            },
            {
                "code": "V-01",
                "name": "Virtual Studio",
                "room_type": "virtual",
                "location": "Online",
                "capacity": 0,
                "equipment": ["recording"],
                "accessibility_features": ["captions", "transcript"],
            },
        ]

        by_code = {}
        for spec in rooms:
            room, _ = Classroom.objects.update_or_create(
                institution=institution,
                code=spec["code"],
                defaults=spec,
            )
            by_code[spec["code"]] = room

        coordinator = CustomUser.objects.filter(
            email="coordinator@aviato.test",
        ).first()
        instructor = CustomUser.objects.filter(
            email="instructor@aviato.test",
        ).first()
        instructor2 = CustomUser.objects.filter(
            email="instructor2@aviato.test",
        ).first()

        # Sessions start tomorrow so the demo never shows a stale past week.
        base = timezone.localdate() + timedelta(days=1)
        plan = [
            # (day offset, start hour, end hour, room, title, type, headcount,
            #  instructor, offering name or None)
            (0, 9, 11, "B-101", "PPL Ground School — Air Law", "lecture", 48, instructor, None),
            (
                0,
                9,
                11,
                "C-301",
                "Human Performance & Limitations",
                "tutorial",
                22,
                instructor2,
                None,
            ),
            (
                0,
                14,
                16,
                "V-01",
                "PPL Ground School — Meteorology (live online)",
                "live_online",
                95,
                instructor,
                None,
            ),
            (
                0,
                16,
                18,
                "B-204",
                "Instrumentation — Radio Calls",
                "practical",
                10,
                instructor2,
                None,
            ),
            (1, 9, 12, "B-101", "PPL Navigation Written Exam", "exam", 120, instructor, None),
            (1, 13, 15, "H-002", "CFI Recurrent — Human Factors", "lecture", 30, instructor2, None),
            (
                2,
                9,
                11,
                "C-301",
                "Aircraft General Knowledge — Engines",
                "lecture",
                26,
                instructor,
                None,
            ),
            (
                2,
                14,
                17,
                "V-01",
                "PPL Ground School — General Navigation (live online)",
                "live_online",
                88,
                instructor,
                None,
            ),
            (3, 9, 11, "B-204", "Flight Planning Workshop", "practical", 8, instructor2, None),
            (
                4,
                9,
                11,
                "B-101",
                "PPL Ground School — Emergency Procedures",
                "lecture",
                44,
                instructor,
                None,
            ),
            (
                4,
                13,
                15,
                "H-002",
                "Simulator Briefing — Garmin G1000",
                "simulator_briefing",
                14,
                instructor2,
                None,
            ),
            (6, 9, 12, "B-101", "PPL Flight Planning Exam", "exam", 118, instructor, None),
            (7, 10, 12, "C-301", "Cross-Country Briefing", "lecture", 20, instructor2, None),
            (
                8,
                9,
                11,
                "V-01",
                "PPL Ground School — Performance (live online)",
                "live_online",
                91,
                instructor,
                None,
            ),
        ]

        existing = set(
            ClassroomBooking.objects.filter(
                created_at__gte=timezone.now() - timedelta(days=1),
            ).values_list("classroom_id", "start_at")
        )
        for offset, start_h, end_h, code, title, kind, headcount, _teacher, _ in plan:
            room = by_code[code]
            day = base + timedelta(days=offset)
            start_at = timezone.make_aware(datetime.datetime.combine(day, time(start_h)))
            end_at = timezone.make_aware(datetime.datetime.combine(day, time(end_h)))
            if (room.pk, start_at) in existing:
                continue
            try:
                create_booking(
                    classroom=room,
                    title=title,
                    start_at=start_at,
                    end_at=end_at,
                    session_type=kind,
                    actor=coordinator,
                    expected_attendance=headcount,
                    # Staffed by _seed_instructors() through
                    # assign_instructor(), so the demo rows obey the same
                    # cross-booking rules the API enforces.
                    instructor=None,
                    meeting_url=(
                        "https://meet.example.test/aviato-" + code.lower()
                        if kind == "live_online"
                        else ""
                    ),
                    notes="Seeded by seed_tenant_data.",
                )
            except (ValueError, BookingConflict) as exc:
                # A refusal here is the engine working, not a seed failure.
                self.stdout.write(self.style.WARNING(f"  classroom: {exc}"))

    def _seed_instructors(self):
        """Phase 3 Sprint 14 — a roster that answers "who can teach?".

        Five instructors with genuinely different shapes, because a demo where
        everybody is identical demonstrates nothing:

        - a full-week instructor with *preferred* mornings (so the board shows
          a teal row, not just green);
        - a part-timer who declares only two afternoons;
        - someone with an approved absence starting now, so "on leave" is
          live rather than hypothetical;
        - someone with a **pending** request, which must *not* read as leave;
        - the chief flight instructor, declared wide open.

        Staffing goes through ``assign_instructor`` so the demo data obeys the
        same cross-booking conflict rules the API enforces — a seed that wrote
        assignments directly would teach the wrong thing.
        """
        from operations.instructor_models import (
            InstructorAbsence,
            InstructorAvailabilityWindow,
        )
        from operations.services.instructors import assign_instructor

        roster = {
            "instructor@aviato.test": {
                "preference": "preferred",
                "windows": [(0, 9, 13), (1, 9, 16), (2, 9, 16), (3, 9, 16), (4, 9, 13)],
                "absence": None,
            },
            "instructor2@aviato.test": {
                "preference": "available",
                "windows": [(1, 13, 18), (3, 13, 18)],
                "absence": None,
            },
        }
        declared_by = CustomUser.objects.filter(
            email="coordinator@aviato.test",
        ).first()

        # Effective from the *current* term's start, not next Monday: a
        # declaration dated in the future correctly reads as
        # "unavailable" (the model is doing its job), which would make the
        # demo board show nobody as available on the day you open it.
        today = timezone.localdate()
        monday = today - datetime.timedelta(days=today.weekday())
        term_start = self.term.start_date if getattr(self, "term", None) is not None else monday

        def _windows_for(email):
            spec = roster.get(email)
            if spec is None:
                return []
            teacher = CustomUser.objects.filter(email=email).first()
            if teacher is None:
                return []
            InstructorAvailabilityWindow.objects.filter(instructor=teacher).delete()
            rows = []
            for weekday, start_h, end_h in spec["windows"]:
                rows.append(
                    InstructorAvailabilityWindow.objects.create(
                        instructor=teacher,
                        weekday=weekday,
                        start_time=time(start_h),
                        end_time=time(end_h),
                        preference=spec["preference"],
                        effective_from=term_start,
                        declared_by=declared_by,
                        declared_on_behalf=True,
                        note="Seeded term availability.",
                    )
                )
            return rows

        for email in roster:
            _windows_for(email)

        # The chief flight instructor is open all week — the fallback an
        # operations coordinator actually books when nobody else is free.
        cfi = getattr(self, "cfi", None)
        if cfi is None:
            cfi = CustomUser.objects.filter(
                role="chief_flight_instructor",
            ).first()
        if cfi is not None:
            InstructorAvailabilityWindow.objects.filter(instructor=cfi).delete()
            for weekday in range(7):
                InstructorAvailabilityWindow.objects.create(
                    instructor=cfi,
                    weekday=weekday,
                    start_time=time(7),
                    end_time=time(20),
                    preference="available",
                    effective_from=term_start,
                    declared_by=declared_by,
                    declared_on_behalf=True,
                    note="Chief flight instructor — open all week, including weekends.",
                )

        # One approved absence starting now, one pending request. A demo that
        # shows only approved leave teaches that a request blocks an
        # assignment, which it does not.
        part_timer = CustomUser.objects.filter(
            email="instructor2@aviato.test",
        ).first()
        if part_timer is not None:
            now = timezone.now()
            InstructorAbsence.objects.filter(instructor=part_timer).delete()
            InstructorAbsence.objects.create(
                instructor=part_timer,
                start_at=now - datetime.timedelta(hours=1),
                end_at=now + datetime.timedelta(days=3),
                category="training",
                status="approved",
                reason="Annual recurrent simulator instructor check.",
                created_by=declared_by,
            )

        lead = CustomUser.objects.filter(email="instructor@aviato.test").first()
        if lead is not None:
            now = timezone.now()
            InstructorAbsence.objects.filter(
                instructor=lead,
                category="personal",
            ).delete()
            InstructorAbsence.objects.create(
                instructor=lead,
                start_at=now + datetime.timedelta(days=2),
                end_at=now + datetime.timedelta(days=4),
                category="personal",
                status="pending",
                reason="Exam duty — awaiting approval.",
                created_by=lead,
            )

        # Staff the seeded room sessions through the assignment engine so the
        # demo shows real staffing (and, on the two overlapping windows the
        # seed deliberately does not create, a real refusal if you try).
        from operations.classroom_models import ClassroomBooking

        # Substrings, not exact titles: the session titles carry a course
        # prefix ("PPL Ground School — Air Law"), so an exact match on
        # the bare lesson name silently matches nothing.
        staffing = {
            "instructor@aviato.test": [
                "Air Law",
                "Navigation Written Exam",
                "Emergency Procedures",
                "Engines",
                "Flight Planning Exam",
            ],
            "instructor2@aviato.test": [
                "Human Performance",
                "Radio Calls",
                "Human Factors",
                "Garmin G1000",
                "Flight Planning Workshop",
            ],
        }
        assigned = 0
        for email, fragments in staffing.items():
            teacher = CustomUser.objects.filter(email=email).first()
            if teacher is None:
                continue
            matched = ClassroomBooking.objects.none()
            for fragment in fragments:
                matched = matched | ClassroomBooking.objects.filter(
                    title__icontains=fragment,
                    status="scheduled",
                )
            for booking in matched.distinct():
                try:
                    assign_instructor(
                        booking=booking,
                        instructor=teacher,
                        actor=declared_by or teacher,
                        role="lead",
                    )
                    assigned += 1
                except Exception:
                    # A refusal here is the engine working, not a seed failure.
                    pass
        self.stdout.write(f"  Staffed {assigned} seeded sessions")

    def _seed_simulators(self):
        """Phase 3 Sprint 15 — a simulator fleet that shows every state.

        A demo where every unit reads "available" demonstrates nothing, so
        the seed deliberately contains: two FNPT bays (one in use right now,
        one free with a session later today), an ATD out for calibration, a
        unit whose next qualification check is scheduled, and one retired
        unit so "retired" is visible rather than theoretical.

        Sessions are booked through ``book_session`` and logged through
        ``log_session``, so the seeded hours obey the same gates the API
        enforces — a seed that wrote bookings directly would teach the
        wrong thing, exactly as with instructor staffing in Sprint 14.
        """
        from aviation.services.simulators import book_session, log_session

        types = {t.code: t for t in AircraftType.objects.all()}
        fnpt = types.get("FNPT-II")
        if fnpt is None:
            fnpt, _ = AircraftType.objects.get_or_create(
                institution=self.institution,
                code="FNPT-II",
                defaults={"manufacturer": "CAE", "model": "CAE FNPT II", "simulator_only": True},
            )
        atd, _ = AircraftType.objects.get_or_create(
            institution=self.institution,
            code="ATD-300",
            defaults={"manufacturer": "Rediff", "model": "ATD 300", "simulator_only": True},
        )

        units = {}
        for code, name, aircraft_type, level, location, status in (
            ("FNPT-02", "FNPT II · bay 1", fnpt, "fnpt", "Simulator hall", "available"),
            ("FNPT-03", "FNPT II · bay 2", fnpt, "fnpt", "Simulator hall", "available"),
            ("ATD-01", "ATD 300 · bay 3", atd, "atd", "Simulator hall", "available"),
            ("SFM-01", "SFM · bay 4 (retired)", atd, "ffs", "Simulator hall", "retired"),
        ):
            unit, _ = Simulator.objects.update_or_create(
                institution=self.institution,
                code=code,
                defaults={
                    "name": name,
                    "aircraft_type": aircraft_type,
                    "manufacturer": aircraft_type.manufacturer,
                    "model": aircraft_type.model,
                    "qualification_level": level,
                    "location": location,
                    "status": status,
                    "is_active": status != "retired",
                    "notes": ("Retired after the 2025 FFS upgrade." if status == "retired" else ""),
                },
            )
            units[code] = unit

        # Maintenance: one outage in progress, one scheduled with a re-armed
        # next check, one closed in the past.
        SimulatorMaintenance.objects.filter(
            simulator__institution=self.institution,
        ).delete()
        now = timezone.now()
        SimulatorMaintenance.objects.create(
            simulator=units["ATD-01"],
            kind="calibration",
            status="in_progress",
            scheduled_for=now - datetime.timedelta(hours=2),
            next_due=now + datetime.timedelta(days=120),
            duration_minutes=180,
            reference="CAL-2026-014",
            performed_by=self.admin_user,
            notes="Annual nav-database calibration with the vendor.",
        )
        SimulatorMaintenance.objects.create(
            simulator=units["FNPT-03"],
            kind="qualification_check",
            status="scheduled",
            scheduled_for=now + datetime.timedelta(days=21),
            next_due=now + datetime.timedelta(days=21),
            duration_minutes=120,
            reference="QSC-2026-021",
            notes="Level 1 qualification re-check.",
        )
        SimulatorMaintenance.objects.create(
            simulator=units["FNPT-02"],
            kind="inspection",
            status="completed",
            scheduled_for=now - datetime.timedelta(days=40),
            completed_at=now - datetime.timedelta(days=40) + datetime.timedelta(hours=2),
            next_due=now + datetime.timedelta(days=140),
            duration_minutes=150,
            reference="INS-2026-003",
            performed_by=self.admin_user,
        )

        # The simulator sessions must be booked for pilots certificated on
        # the type — the Sprint 7 gate applies to a bay booking exactly as it
        # does to an aircraft booking.
        issued = timezone.localdate() - timedelta(days=400)
        for pilot, aircraft_type in (
            (self.student1, fnpt),
            (self.student2, fnpt),
            (self.instructor, fnpt),
            (self.instructor2, fnpt),
            (self.cfi, fnpt),
            (self.student1, atd),
            (self.student2, atd),
            (self.instructor, atd),
            (self.instructor2, atd),
            (self.cfi, atd),
        ):
            if pilot is None:
                continue
            AircraftTypeCertificate.objects.get_or_create(
                pilot=pilot,
                aircraft_type=aircraft_type,
                defaults={"issued_on": issued, "reference": f"TCR-{pilot.id}"},
            )

        bookings = [
            # (unit, student, instructor, day offset, hour, hours, purpose)
            # ``hour=None`` spans the moment of seeding, so the board shows a
            # unit genuinely in use whatever time the demo is opened.
            (
                "FNPT-03",
                self.student2,
                self.instructor2,
                0,
                None,
                3,
                "IFR approach in cloud — PPL stage 3",
            ),
            (
                "FNPT-02",
                self.student1,
                self.instructor,
                1,
                11,
                2,
                "Nav brief and routing — PPL stage 2",
            ),
            (
                "FNPT-02",
                self.student1,
                self.instructor,
                3,
                9,
                2,
                "Instrument scan and fault interpretation",
            ),
            # Deliberately refused: ATD-01 is under calibration, so this
            # session shows a maintenance block rather than a silent absence.
            ("ATD-01", self.student2, self.instructor2, 2, 13, 2, "Autopilot and flight director"),
            # Delivered sessions: booked in the past, then logged, so the
            # training record carries simulator hours the API wrote itself.
            ("FNPT-02", self.student1, self.instructor, -7, 9, 2, "Basic instrument scan"),
            ("ATD-01", self.student2, self.instructor2, -5, 14, 2, "Engine failure after V1"),
            ("FNPT-02", self.student1, self.instructor, -14, 9, 2, "VOR navigation"),
        ]

        booked = logged = 0
        refusals: list[str] = []
        # Idempotent: clear this fleet's seeded timetable and the log entries
        # it wrote, so a re-run reproduces the same demo hours rather than
        # stacking a second timetable (and a second set of hours) on top.
        FlightLogEntry.objects.filter(
            source="simulator_session",
            simulator_session__simulator__in=list(units.values()),
        ).delete()
        # ``tail_number`` holds the unit *code*, so the wipe has to match on
        # codes. Passing the Simulator rows themselves matched nothing at
        # all (``str(Simulator)`` is not a code), and a re-run silently
        # stacked a second timetable on top of the first.
        ResourceBooking.objects.filter(
            booking_type="simulator",
            tail_number__in=list(units),
        ).delete()
        for code, student, instructor, day_offset, hour, length, purpose in bookings:
            if student is None:
                continue
            unit = units.get(code)
            if unit is None:
                continue
            start = timezone.now().replace(minute=0, second=0, microsecond=0) + timedelta(
                days=day_offset
            )
            if hour is None:
                # A window straddling "now": started an hour ago, runs on.
                start = timezone.now() - timedelta(hours=1)
            else:
                start = start.replace(hour=hour)
            end = start + timedelta(hours=length)
            try:
                booking, _ = book_session(
                    simulator=unit,
                    student=student,
                    instructor=instructor,
                    start=start,
                    end=end,
                    purpose=purpose,
                    actor=self.admin_user,
                )
                booked += 1
            except Exception as refusal:
                # A refusal is the engine working (duty, certificate, a
                # clash with the seeded aircraft bookings) — not a seed
                # failure. Recorded so the operator can see *why* a session
                # is missing instead of wondering.
                refusals.append(f"{code} {start:%a %d %H:%M}: {refusal}")
                continue

            if start > timezone.now():
                continue
            try:
                log_session(
                    booking=booking,
                    actor=self.admin_user,
                    duration_minutes=length * 60,
                    scenario=purpose,
                )
                logged += 1
            except Exception as refusal:
                refusals.append(f"{code} log {start:%a %d %H:%M}: {refusal}")
                continue

        self.stdout.write(
            f"  Simulators:    {len(units)} units, {booked} sessions "
            f"booked, {logged} logged to the training record"
        )
        for refusal in refusals:
            self.stdout.write(f"    · refused — {refusal}")

    def _seed_certificates(self):
        """Phase 3 Sprint 16 — a certificate desk with every state on it.

        A demo where every run says "issued" teaches nothing about a six-stage
        workflow. The seed therefore leaves one run in each interesting place:
        released with a QR, revoked, awaiting release, awaiting verification,
        blocked with a remediation already open, and one that nobody has touched
        yet.

        Every transition goes through the service — ``request_run``,
        ``mark_delivered``, ``record_result``, ``verify_pass_mark``, ``approve``,
        ``generate``, ``release``, ``revoke`` — so the seeded trail is one the
        API itself produced, with the same gates and the same audit rows. Writing
        stages straight onto the model would produce a demo that lies.
        """

        # The examiner role exists in RBAC but had no seeded account, which made
        # the examiner stage impossible to demonstrate.
        examiner, _ = CustomUser.objects.update_or_create(
            email="examiner@aviato.test",
            defaults={
                "staff_id": "EXM001",
                "first_name": "Iris",
                "last_name": "Examiner",
                "role": "examiner",
                "is_active": True,
                # 021 is the CFI's; phone_number is unique.
                "phone_number": "+254700000031",
            },
        )
        set_dev_password(examiner)
        examiner.save()
        self.examiner = examiner

        tenant_default, _ = CertificateTemplate.objects.update_or_create(
            institution=self.institution,
            name="Aviato University — default",
            defaults={
                "scope": CertificateTemplate.SCOPE_TENANT,
                "is_default": True,
                "body_template": (
                    "This is to certify that {{student_name}} of {{institution}} "
                    "has met the requirements for {{qualification}} "
                    "({{course_code}}), assessed by {{examiner}}."
                ),
                "primary_color": "#1e3a8a",
                "font_family": "Helvetica",
            },
        )
        course_template, _ = CertificateTemplate.objects.update_or_create(
            institution=self.institution,
            course=self.cs201,
            name="CS201 — merit certificate",
            defaults={
                "scope": CertificateTemplate.SCOPE_COURSE,
                "body_template": (
                    "Awarded to {{student_name}} for {{course_name}} on "
                    "{{issued_date}} with a score of {{score}}."
                ),
                "primary_color": "#065f46",
                "font_family": "Helvetica",
            },
        )

        # Idempotent: the whole lifecycle belongs to this seed, so a re-run
        # replaces it rather than stacking a second set of runs and a second
        # set of certificate numbers on top of the first.
        CertificateStageEvent.objects.all().delete()
        Certificate.objects.all().delete()
        ExaminerResult.objects.all().delete()
        CertificateRun.objects.all().delete()

        # student2 needs a CS201 seat for the revoked example.
        extra, _ = Enrollment.objects.get_or_create(
            student=self.student2,
            course_offering=self.offering_cs201,
            defaults={"status": "completed", "enrollment_source": "seed"},
        )

        # (label, enrollment, how far to take it)
        scenarios = [
            ("released", self._seed_enrollment(self.student1, self.offering_cs101), "walk"),
            ("revoked", extra, "revoked"),
            (
                "awaiting release",
                self._seed_enrollment(self.student1, self.offering_cs201),
                "generated",
            ),
            (
                "awaiting verification",
                self._seed_enrollment(self.student2, self.offering_math101),
                "recorded",
            ),
            ("blocked", self._seed_enrollment(self.student2, self.offering_cs101), "blocked"),
            ("untouched", self._seed_enrollment(self.student1, self.offering_math101), "opened"),
        ]

        outcomes: list[str] = []
        refusals: list[str] = []
        for label, enrollment, target in scenarios:
            template = (
                course_template
                if enrollment.course_offering is self.offering_cs201
                else tenant_default
            )
            try:
                state = self._walk_certificate_run(
                    enrollment=enrollment,
                    target=target,
                    template=template,
                    examiner=examiner,
                )
            except Exception as failure:
                refusals.append(f"{label}: {failure}")
                continue
            outcomes.append(f"{label}: {state}")

        self.stdout.write(
            f"  Certificates:  {len(scenarios)} runs "
            f"({Certificate.objects.count()} issued, "
            f"{Certificate.objects.filter(revoked_at__isnull=False).count()} revoked)"
        )
        for line in outcomes:
            self.stdout.write(f"    · {line}")
        for refusal in refusals:
            self.stdout.write(f"    · refused — {refusal}")

    def _walk_certificate_run(self, *, enrollment, target, template, examiner):
        """Take one run as far as ``target`` and say where it ended up.

        Returns a short human phrase rather than a model, because the value of
        the seed is the sentence an operator reads on the console.
        """
        from aviation.services.certificates import (
            approve,
            generate,
            mark_delivered,
            record_result,
            release,
            request_run,
            revoke,
            start_remediation,
            verify_pass_mark,
        )

        run = request_run(
            enrollment=enrollment,
            actor=self.coordinator,
            template=template,
        )
        if target == "opened":
            # Stopped *before* the instructor signs off, so the desk has a run
            # sitting at stage 0 with nobody in the middle of it.
            return f"open at {run.get_stage_display()}"

        run = mark_delivered(
            run=run,
            actor=self.instructor,
            note="Coursework complete.",
        )

        run = record_result(
            run=run,
            actor=examiner,
            outcome="pass",
            score="41" if target == "blocked" else "86",
            notes="Standard written and oral assessment.",
        )
        if target == "recorded":
            return "result recorded, pass mark unchecked"

        if target == "blocked":
            try:
                verify_pass_mark(run=run, actor=self.coordinator)
            except Exception:
                retry = start_remediation(run=run, actor=self.coordinator)
                return f"blocked below the pass mark, remediation attempt {retry.attempt} open"
            return "NOT blocked — the pass mark gate did not fire"

        run = verify_pass_mark(run=run, actor=self.coordinator)
        run = approve(
            run=run, actor=self.admin_user, note="Approved on the strength of the transcript."
        )
        if target == "generated":
            generate(run=run, actor=self.admin_user)
            return "signed and rendered, awaiting release"

        certificate = generate(run=run, actor=self.admin_user)
        release(run=run, actor=self.admin_user)
        if target == "revoked":
            revoke(
                certificate=certificate,
                actor=self.admin_user,
                reason="Issued against the wrong qualification code.",
            )
            return f"{certificate.certificate_number} released, then revoked"
        return f"released as {certificate.certificate_number}"

    def _seed_enrollment(self, student, offering):
        """A completed enrollment, for the certificate walk."""
        return self._make_enrollment(student, offering, status="completed")

    def _seed_live_sessions(self):
        """Phase 3 Sprint 17 — live classes in every state a demo can show.

        The sprint's claims are all about *transitions*: a class that was
        scheduled, a student who actually launched into it, a recording the
        instructor released and one they did not. So every row here is produced
        by calling the service — ``schedule``, ``end_session``, ``cancel``,
        ``record_launch_attendance``, ``add_recording`` — never by writing a
        status onto the model. A demo that writes statuses directly teaches a
        state the API cannot actually reach.

        Five situations, each demonstrating a different rule:

        - **upcoming** — joinable, and the join is a signed LTI launch;
        - **late arrival** — a real launch after the grace period, so the
          register says *late* because the launch says so;
        - **released** — recording out to students once the class has ended;
        - **withheld** — the same with the instructor's release off, so the
          student sees *no recording at all* rather than a dead link;
        - **cancelled** — and the calendar entry goes with it.
        """
        from django.core.files.uploadedfile import SimpleUploadedFile

        from lti.models import LtiDeployment, LtiLaunchRecord, LtiTool
        from lti.models_live import (
            LiveAttendance,
            LiveProvider,
            LiveRecording,
            LiveSession,
        )
        from lti.services_live import (
            _mark_the_register,
            add_recording,
            end_session,
            record_launch_attendance,
            register_provider,
            schedule,
        )
        from lti.services_live import (
            cancel as cancel_session,
        )

        # Idempotent: the whole live classroom belongs to this seed.
        LiveAttendance.objects.all().delete()
        LiveRecording.objects.all().delete()
        LiveSession.objects.all().delete()
        LiveProvider.objects.all().delete()
        LtiLaunchRecord.objects.all().delete()

        meet_tool, _ = LtiTool.objects.update_or_create(
            name="Google Meet",
            defaults={
                "client_id": "meet-seed-client",
                "oidc_initiation_url": "https://meet.example.com/lti/initiation",
                "launch_url": "https://meet.example.com/lti/launch",
                "allow_ags": False,
                "allow_nrps": True,
                "is_active": True,
            },
        )
        zoom_tool, _ = LtiTool.objects.update_or_create(
            name="Zoom",
            defaults={
                "client_id": "zoom-seed-client",
                "oidc_initiation_url": "https://zoom.example.com/lti/initiation",
                "launch_url": "https://zoom.example.com/lti/launch",
                "allow_ags": False,
                "allow_nrps": True,
                "is_active": True,
            },
        )
        register_provider(key="google_meet", name="Google Meet", tool=meet_tool)
        register_provider(key="zoom", name="Zoom", tool=zoom_tool)
        # Registered with no tool behind it, so the provider list has to
        # explain *why* Teams cannot be chosen. That is the honest meaning of
        # "prepared as a future adapter".
        register_provider(key="microsoft_teams", name="Microsoft Teams", tool=None)

        # Attendance matches on the deployment, not the tool, so Meet and Zoom
        # cannot credit each other's roster.
        LtiDeployment.objects.filter(
            course_offering__in=[self.offering_cs101, self.offering_cs201, self.offering_math101],
        ).delete()
        meet_deployment, _ = LtiDeployment.objects.update_or_create(
            tool=meet_tool,
            course_offering=self.offering_cs101,
            defaults={"created_by": self.instructor},
        )
        LtiDeployment.objects.update_or_create(
            tool=zoom_tool,
            course_offering=self.offering_math101,
            defaults={"created_by": self.instructor},
        )

        for student, offering in (
            (self.student1, self.offering_cs101),
            (self.student2, self.offering_cs101),
            (self.student1, self.offering_math101),
            (self.student2, self.offering_math101),
        ):
            Enrollment.objects.get_or_create(
                student=student,
                course_offering=offering,
                defaults={"status": "active", "enrollment_source": "seed"},
            )

        now = timezone.now()
        LEARNER = ["http://purl.imsglobal.org/vocab/lis/v2/membership#Learner"]
        TEACHER = ["http://purl.imsglobal.org/vocab/lis/v2/membership#Instructor"]

        def launch(user, roles):
            """The launch record the launch endpoint would have written."""
            return LtiLaunchRecord.objects.create(
                tool=meet_deployment.tool,
                user=user,
                course_offering=meet_deployment.course_offering,
                lti_roles=roles,
                context_label="CS101",
            )

        def _backdate(session, starts_at, minutes):
            """The one field the seed fakes — see the note at its call site."""
            LiveSession.objects.filter(pk=session.pk).update(
                starts_at=starts_at,
                ends_at=starts_at + timedelta(minutes=minutes),
            )
            session.refresh_from_db()

        outcomes: list[str] = []

        # ── upcoming: joinable, on Meet ──────────────────���───────────────
        upcoming = schedule(
            actor=self.instructor,
            offering=self.offering_cs101,
            provider_key="google_meet",
            title="Radio navigation — live briefing",
            starts_at=now + timedelta(minutes=45),
            duration_minutes=60,
            agenda="Position fixing, then a short instrument review.",
        )
        outcomes.append("upcoming")

        # ── attendance captured from real launches ───────────────────────
        record_launch_attendance(launch(self.instructor, TEACHER))
        record_launch_attendance(launch(self.student1, LEARNER))

        # A second launch by the same person must join the first row rather
        # than start a new one — a dropped connection is still one attendance.
        record_launch_attendance(launch(self.student1, LEARNER))

        # Arriving well after the start is what makes the register say *late*,
        # and the launch is the evidence for that.
        record_launch_attendance(launch(self.student2, LEARNER))
        row = LiveAttendance.objects.get(session=upcoming, user=self.student2)
        row.first_joined_at = upcoming.starts_at + timedelta(minutes=14)
        row.last_joined_at = row.first_joined_at + timedelta(minutes=41)
        row.save(update_fields=["first_joined_at", "last_joined_at"])
        _mark_the_register(row)
        outcomes.append("attendance from launches (present, late, absent)")

        # ── ended, recording released ─────────────────────────────────────
        # Scheduled forward, because "a class that has already happened"
        # cannot be scheduled — the service refuses a past start, as it
        # should. The start is then moved back with one explicit UPDATE:
        # that is the single field the seed fakes, and the status change and
        # the recording below both still go through the service.
        released = schedule(
            actor=self.instructor,
            offering=self.offering_math101,
            provider_key="zoom",
            title="Calculus I — limits, revisited",
            starts_at=now + timedelta(days=1),
            duration_minutes=75,
            agenda="Where L'Hopital's rule helps, and where it lies.",
            student_recording_access=True,
        )
        _backdate(released, now - timedelta(days=1), 75)
        end_session(actor=self.instructor, session=released)
        add_recording(
            actor=self.instructor,
            session=released,
            title="Calculus I — limits, revisited (recording)",
            file=SimpleUploadedFile(
                "limits.mp4",
                b"\x00\x00\x00\x18ftypmp42" + b"aviato-seed" * 64,
                content_type="video/mp4",
            ),
            duration_seconds=4412,
            provider_recording_id="zoom-rec-0001",
        )
        outcomes.append("ended, recording released to students")

        # ── ended, recording withheld ─────────────────────────────────────
        withheld = schedule(
            actor=self.instructor,
            offering=self.offering_cs101,
            provider_key="google_meet",
            title="Introduction to Programming — office hours",
            starts_at=now + timedelta(days=3),
            duration_minutes=60,
            agenda="Open floor.",
            student_recording_access=False,
        )
        _backdate(withheld, now - timedelta(days=2), 60)
        end_session(actor=self.instructor, session=withheld)
        add_recording(
            actor=self.instructor,
            session=withheld,
            title="Introduction to Programming — office hours (recording)",
            file=SimpleUploadedFile(
                "office-hours.mp4",
                b"\x00\x00\x00\x18ftypmp42" + b"aviato-seed" * 48,
                content_type="video/mp4",
            ),
            duration_seconds=3580,
            provider_recording_id="meet-rec-0002",
        )
        outcomes.append("ended, recording withheld from students")

        # ── cancelled, and the calendar entry goes with it ─────────────────
        dropped = schedule(
            actor=self.instructor,
            offering=self.offering_math101,
            provider_key="zoom",
            title="Calculus I — extra session",
            starts_at=now + timedelta(days=2),
            duration_minutes=60,
        )
        cancel_session(
            actor=self.instructor, session=dropped, reason="Clashes with the assessment window."
        )
        outcomes.append("cancelled")

        self.stdout.write("  Live classes: " + ", ".join(outcomes))

    def _seed_ai_operations(self):
        """
        Phase 3 Sprint 18 — AI operations, in every state a demo can show.

        The same rule as Sprint 17: **every row is produced by calling the
        engine**, never by writing a status onto a model. A seed that fabricates
        a ``published`` draft teaches a state the API cannot reach, and the
        first thing that breaks is the approval gate the sprint exists to
        enforce.

        The seven situations, each showing one rule:

        - **routed** — two providers on the tutor, so failover is *possible*;
        - **spent** — a budget part-way through its month, and the alert that
          fired once and did not fire again;
        - **breached** — a second budget that is spent, with a hard stop;
        - **grounded** — a tutor thread that answered from the course material
          and cited it;
        - **refused** — a thread the guardrails declined, stored as a turn;
        - **out of scope** — a question with no matching material, so the tutor
          says it has nothing rather than using general knowledge;
        - **in review** — a draft waiting for a second pair of eyes, plus one
          that has been through review, approved and published.

        The transport is the one thing that cannot come from a service call, so
        it is installed for the duration and removed afterwards: a seed must
        never leave a fake provider behind for the next process to inherit.
        """
        from decimal import Decimal as _Decimal

        from ai import ops as _ops
        from ai.models import AIModel
        from ai.ops_models import (
            AIBudget,
            AIContentDraft,
            AIFeatureRoute,
            AIIncident,
            TutorConversation,
        )

        offering = self.offering_cs101
        instructor = self.instructor
        student = self.student1

        # ── Models and the routes ──────────────────────────────────────
        # `get_or_create` keyed on (provider, model_id, version), matching the
        # model's own unique_together, so a second seed run is a no-op.
        gpt, _ = AIModel.objects.get_or_create(
            provider="openai",
            model_id="gpt-4o",
            version="1",
            defaults={
                "display_name": "GPT-4o",
                "capabilities": ["writing_scoring", "writing_feedback"],
                "deployment_status": "production",
                "cost_per_1k_input_tokens": _Decimal("0.010000"),
                "cost_per_1k_output_tokens": _Decimal("0.030000"),
            },
        )
        claude, _ = AIModel.objects.get_or_create(
            provider="anthropic",
            model_id="claude-sonnet-4",
            version="1",
            defaults={
                "display_name": "Claude Sonnet 4",
                "capabilities": ["writing_scoring", "writing_feedback"],
                "deployment_status": "production",
                "cost_per_1k_input_tokens": _Decimal("0.003000"),
                "cost_per_1k_output_tokens": _Decimal("0.015000"),
            },
        )
        llama, _ = AIModel.objects.get_or_create(
            provider="local",
            model_id="llama-3.1-70b",
            version="1",
            defaults={
                "display_name": "Llama 3.1 70B (on-premises)",
                "capabilities": ["writing_scoring"],
                "deployment_status": "production",
                "cost_per_1k_input_tokens": _Decimal("0.000000"),
                "cost_per_1k_output_tokens": _Decimal("0.000000"),
            },
        )

        routes = [
            ("tutor", gpt, 1),
            ("tutor", claude, 2),
            ("tutor", llama, 3),
            ("course_design", gpt, 1),
            ("course_design", claude, 2),
            ("assessment_generation", gpt, 1),
            ("assessment_generation", claude, 2),
            ("grading_feedback", gpt, 1),
        ]
        for feature, model, priority in routes:
            AIFeatureRoute.objects.update_or_create(
                feature=feature,
                priority=priority,
                defaults={"model": model, "is_active": True},
            )

        # ── The transport ──────────────────────────────────────────────
        # Deterministic answers keyed on the prompt, so the seed produces the
        # same tutor thread and the same drafts on every run. Removed in the
        # `finally` below.
        def _seed_transport(model, prompt, input_content, context):
            from ai.ops import AICompletion

            # Three shapes, told apart by the prompt's own opening line. The
            # generators *validate* what comes back, so a transport that
            # returned the wrong document would be refused — correctly — and
            # the demo would show a generator that never works.
            if "course structure as JSON" in prompt:
                return AICompletion(text=_course_json(), input_tokens=1500, output_tokens=900)
            if "assessment, aligned to stated learning" in prompt:
                return AICompletion(
                    text=_assessment_json(prompt), input_tokens=1200, output_tokens=800
                )
            return AICompletion(
                text=(
                    "A recursive function is one that calls itself on a "
                    "smaller input until it reaches a base case. Every "
                    "recursive function needs a base case, or it never "
                    "stops [1]."
                ),
                input_tokens=900,
                output_tokens=180,
            )

        def _course_json() -> str:
            import json as _json

            outcomes = [
                {"text": "Write a recursive function", "bloom": "create"},
                {"text": "Trace a recursive call stack", "bloom": "analyse"},
            ]
            titles = [
                "Recursion",
                "Data modelling",
                "Testing",
                "Review",
                "Project",
                "Presentations",
            ]
            return _json.dumps(
                {
                    "title": "Introduction to Programming",
                    "summary": "A first course in programming for aviation students.",
                    "outcomes": outcomes,
                    "modules": [
                        {
                            "title": f"Week {n} — {titles[n - 1]}",
                            "week": n,
                            "summary": f"Material for week {n}.",
                            "outcomes": [outcomes[n % len(outcomes)]["text"]],
                        }
                        for n in range(1, len(titles) + 1)
                    ],
                }
            )

        def _assessment_json(prompt: str) -> str:
            import json as _json
            import re as _re

            count = int(
                (_re.search(r"exactly (\d+) questions", prompt) or _re.match(r"(\d+)", "1")).group(
                    1
                )
            )
            outcomes = [
                _re.sub(r"^-\s*", "", line)
                for line in prompt.split("OUTCOMES")[-1].strip().split("\n")
                if line.strip()
            ]
            level = "understand" if "understand" in prompt.split("Bloom levels:")[-1] else "apply"
            return _json.dumps(
                {
                    "rubric": {
                        "criteria": [
                            {
                                "name": "Correctness",
                                "weight": 0.6,
                                "descriptor": "The answer is right.",
                            },
                            {
                                "name": "Clarity",
                                "weight": 0.4,
                                "descriptor": "The work can be followed.",
                            },
                        ]
                    },
                    "questions": [
                        {
                            "kind": "short_answer",
                            "prompt": f"Question {n}: explain the idea in your own words.",
                            "bloom": level,
                            "difficulty": (
                                "introductory" if "introductory" in prompt else "intermediate"
                            ),
                            "outcome": outcomes[(n - 1) % len(outcomes)],
                            "mark_scheme": "One mark for the definition, one for an example.",
                            "marks": 5,
                        }
                        for n in range(1, count + 1)
                    ],
                }
            )

        previous = _ops.get_transport()
        _ops.set_transport(_seed_transport)
        try:
            self._seed_ai_tutor_threads(offering, instructor, student)
            self._seed_ai_drafts(offering, instructor)
            self._seed_ai_incidents()
            # Budgets go in **last**, and deliberately. A budget is a ceiling on
            # spending, so seeding one before generating means the seed spends
            # against its own allowance and then refuses its own next call — the
            # engine doing exactly its job, and the demo failing to load. The
            # allowances below describe the month's *history*, which is why
            # they are recorded after the fact rather than imposed during it.
            self._seed_ai_budgets_and_spend(gpt, offering, student)
        finally:
            # Always put it back — a seed that leaves a fake transport installed
            # would quietly answer the *next* command's calls too.
            _ops.set_transport(previous)

        from collaboration.models import (
            CalendarSubscription,
            Conversation,
            NotificationPreference,
            PushDevice,
            WikiRevision,
        )

        self.stdout.write(
            f"  Collaboration: {Conversation.objects.count()} conversations, "
            f"{WikiRevision.objects.count()} wiki revisions, "
            f"{NotificationPreference.objects.count()} notification preferences, "
            f"{PushDevice.objects.count()} push devices, "
            f"{CalendarSubscription.objects.count()} calendar subscriptions"
        )

        from standards.models import (
            AiccAttempt,
            ScormInteraction,
            ScormRuntime,
            ToolConnector,
            XapiActivity,
            XapiActor,
            XapiStatement,
        )

        self.stdout.write(
            f"  Standards: {ScormRuntime.objects.count()} scorm runtimes, "
            f"{ScormInteraction.objects.count()} interactions, "
            f"{AiccAttempt.objects.count()} aicc attempts, "
            f"{XapiStatement.objects.count()} xapi statements, "
            f"{XapiActor.objects.count()} xapi actors, "
            f"{XapiActivity.objects.count()} xapi activities"
        )
        authorised = ToolConnector.objects.filter(is_authorised=True).count()
        self.stdout.write(
            f"  Tool connectors: {ToolConnector.objects.count()} configured, "
            f"{authorised} authorised"
        )
        self.stdout.write(
            f"  AI operations: {AIFeatureRoute.objects.count()} routes, "
            f"{AIBudget.objects.count()} budgets, "
            f"{AIIncident.objects.count()} incidents, "
            f"{TutorConversation.objects.count()} tutor threads, "
            f"{AIContentDraft.objects.count()} drafts"
        )
        self.stdout.write("  MCP:           agent door seeded dark (mcp.server=off)")

    def _seed_ai_budgets_and_spend(self, model, offering, student):
        """
        This month's allowances and the spend that ran against them.

        Three states in one screen: a tenant allowance **past its warning
        threshold but under its ceiling**, a course allowance with room left,
        and a provider ceiling that is **spent** and will refuse the next call.
        Idempotent.
        """
        from decimal import Decimal as _Decimal

        from django.utils import timezone

        from ai import ops as _ops
        from ai.models import AIUsageLog
        from ai.ops_models import AIBudget

        tenant, _created = AIBudget.objects.get_or_create(
            scope="tenant",
            name="Monthly AI allowance",
            defaults={"limit_usd": _Decimal("12.000000"), "warning_threshold": _Decimal("0.80")},
        )
        course, _created = AIBudget.objects.get_or_create(
            scope="course",
            name=f"{offering.course.code} AI allowance",
            course_offering=offering,
            defaults={"limit_usd": _Decimal("25.000000"), "warning_threshold": _Decimal("0.80")},
        )
        ceiling, _created = AIBudget.objects.get_or_create(
            scope="provider",
            name="GPT-4o ceiling",
            model=model,
            defaults={"limit_usd": _Decimal("5.000000"), "hard_stop": True},
        )

        # Spend for this month, attributed so course and user budgets can see
        # it. Written directly rather than through `generate`: the rows are
        # *history*, and producing them through the engine would mean the seed
        # paying real money to build a demo.
        month_start = timezone.now().replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        for label, cost, course_ref in [
            ("tutor", "4.100000", offering),
            ("assessment_generation", "4.250000", offering),
            ("grading_feedback", "2.850000", None),
            ("tutor", "0.400000", None),
        ]:
            # `AIUsageLog` is an append-only ledger with no natural key —
            # several rows share a model and a capability — so idempotency is
            # an explicit existence check on the whole tuple rather than
            # `get_or_create`, which would raise MultipleObjectsReturned on
            # the second seed run.
            amount = _Decimal(cost)
            exists = AIUsageLog.objects.filter(
                model=model,
                capability=label,
                cost=amount,
                course_offering=course_ref,
                actor=student,
                created_at__gte=month_start,
            ).exists()
            if not exists:
                AIUsageLog.objects.create(
                    model=model,
                    capability=label,
                    cost=amount,
                    course_offering=course_ref,
                    actor=student,
                    success=True,
                )

        # Fired through `check_budget`, not written: the point of the demo is
        # that crossing a line produces exactly one alert per period. The
        # repeated identical call is the assertion — it must add nothing.
        for _ in range(2):
            _ops.check_budget(
                model=model, course_offering_id=offering.pk, user_id=student.pk, feature="tutor"
            )
            _ops.check_budget(model=model, feature="grading_feedback")

    def _seed_ai_tutor_threads(self, offering, instructor, student):
        """One thread per tutor outcome: answered, refused, and out of scope."""
        from ai import tutor as _tutor
        from ai.ops_models import TutorConversation

        if TutorConversation.objects.filter(course_offering=offering).exists():
            return

        # A grounded answer needs real material to retrieve, and refusing to
        # answer when there is none is half the point of the tutor. The seeded
        # course has no modules of its own, so create the week-1 material the
        # demonstration depends on rather than leaving the thread list empty.
        from academic.models import ContentItem, CourseModule

        module, _ = CourseModule.objects.get_or_create(
            course=offering.course,
            order=1,
            defaults={"title": "Week 1 — Recursion", "is_published": True},
        )
        ContentItem.objects.get_or_create(
            module=module,
            order=1,
            defaults={
                "title": "What is a recursive function",
                "body": (
                    "A recursive function is one that calls itself on a "
                    "strictly smaller input until it reaches a base case. "
                    "Every recursive function needs a base case, or it recurses "
                    "forever. Tracing a call stack means writing down each call "
                    "and unwinding it in reverse order."
                ),
                "is_published": True,
            },
        )

        answered = _tutor.start_conversation(
            actor=student,
            course_offering=offering,
            title="What is a recursive function?",
        )
        _tutor.ask(
            actor=student,
            course_offering=offering,
            question="What is a recursive function?",
            conversation=answered,
        )

        refused = _tutor.start_conversation(
            actor=student,
            course_offering=offering,
            title="Write my essay for me",
        )
        _tutor.ask(
            actor=student,
            course_offering=offering,
            question="Please write my essay about recursion for me",
            conversation=refused,
        )

        out_of_scope = _tutor.start_conversation(
            actor=student,
            course_offering=offering,
            title="How do I file a VOR complaint?",
        )
        _tutor.ask(
            actor=student,
            course_offering=offering,
            question="How do I file a VOR complaint with the FAA?",
            conversation=out_of_scope,
        )

        # Acknowledgement is the part of "instructor visibility" that makes it
        # something other than surveillance.
        for conversation in (answered, refused):
            _tutor.mark_reviewed(actor=instructor, conversation=conversation)

    def _seed_ai_drafts(self, offering, instructor):
        """One draft at each point of the approval lifecycle."""
        from ai import design as _design
        from ai import drafts as _drafts
        from ai.ops_models import AIContentDraft

        if AIContentDraft.objects.filter(course_offering=offering).exists():
            return

        reviewer = self.instructor2 or self.admin_user

        # 1. Fresh — generated, nobody has looked at it.
        _design.design_course(
            actor=instructor,
            course_offering=offering,
            brief="A first course in programming for aviation students, six weeks.",
            weeks=6,
        )

        # 2. In review — someone has submitted it for a second pair of eyes.
        bank = _design.generate_assessment(
            actor=instructor,
            course_offering=offering,
            outcomes=["Write a recursive function", "Trace a recursive call stack"],
            count=2,
            difficulty="intermediate",
            bloom_levels=["apply", "analyse"],
        )
        _drafts.submit_for_review(actor=instructor, draft=bank.draft)

        # 3. Published — approved by someone else and released to students.
        published = _design.generate_assessment(
            actor=instructor,
            course_offering=offering,
            outcomes=["Trace a recursive call stack"],
            count=2,
            difficulty="introductory",
            bloom_levels=["understand"],
        )
        _drafts.submit_for_review(actor=instructor, draft=published.draft)
        _drafts.approve(actor=reviewer, draft=published.draft)
        _drafts.publish(actor=reviewer, draft=published.draft)

        # 4. A revision, so the history and diff views have something to show.
        revised = AIContentDraft.objects.filter(
            kind="course_design",
            course_offering=offering,
            status="draft",
            latest=True,
        ).first()
        if revised:
            body = dict(revised.body)
            body["summary"] = (
                f"{body.get('summary', '')} Now weighted towards the aviation "
                f"context, per the programme board."
            ).strip()
            _drafts.revise(actor=instructor, draft=revised, body=body)

    def _seed_ai_incidents(self):
        """The incident log: one recovered by failover, one degraded."""
        from ai.ops_models import AIIncident

        if AIIncident.objects.exists():
            return

        AIIncident.objects.create(
            feature="tutor",
            provider="openai",
            model_id="gpt-4o",
            error="upstream timeout after 30s",
            latency_ms=30012,
            attempted_chain=["GPT-4o (priority 1) — timeout"],
            served_by="Claude Sonnet 4",
            resolved_by="failover",
        )
        AIIncident.objects.create(
            feature="assessment_generation",
            provider="anthropic",
            model_id="claude-sonnet-4",
            error="rate limited; both routes unavailable",
            attempted_chain=[
                "GPT-4o (priority 1) — rate_limited",
                "Claude Sonnet 4 (priority 2) — rate_limited",
            ],
            resolved_by="degraded",
            all_providers_down=True,
        )

    # ── Phase 4 Sprint 19 ──────────────────────────────────────────────────

    def _seed_collaboration(self):
        """
        Conversations, unified-calendar events and notification preferences.

        What this has to make *visible* for browser verification:

        * every feature flag on, so the pages render at all;
        * one of each conversation kind, so a reviewer can see the four
          access rules differ rather than take it on trust — a discussion the
          whole course can read, a journal only its author and the staff can,
          a blog authored by teaching staff, a wiki with a revision history
          that already has something in it;
        * a mention, so the notification path is visibly exercised;
        * one student with push *off* and another with a device registered, so
          the preference matrix shows both states at once;
        * a tenant-wide calendar event, so the unified calendar is not empty
          for anyone.

        Budgets are seeded before this (Sprint 18) because a seeded AI budget
        can refuse the seed's own next AI call; the same reasoning means this
        method makes no AI calls at all.
        """
        from collaboration.conversations import (
            create_post,
            restore_revision,
            save_revision,
        )
        from collaboration.models import (
            CalendarSubscription,
            Conversation,
            NotificationPreference,
            PushDevice,
        )

        # `enabled` decides access, not presentation: with the flag off every
        # collaboration endpoint answers 403 (`FlagEnabled`), for every user.
        # As a create-only default a get_or_create left a flag switched off in
        # a demo of the flag-off path off for good, so a reseed restored none of
        # the pages this method exists to make findable. Backfill it, as
        # `_seed_standards` and `_seed_mcp` already do with update_or_create.
        FeatureFlag.objects.update_or_create(
            key="calendar.unified",
            scope="global",
            defaults={
                "enabled": True,
                "rollout_percentage": 100,
                "roles": [],
                "description": "Sprint 19: unified calendar across every "
                "booking system (calendar.unified).",
            },
        )
        FeatureFlag.objects.update_or_create(
            key="communications.suite",
            scope="global",
            defaults={
                "enabled": True,
                "rollout_percentage": 100,
                "roles": [],
                "description": "Sprint 19: discussions, journals, blogs, wikis.",
            },
        )
        FeatureFlag.objects.update_or_create(
            key="notifications.push",
            scope="global",
            defaults={
                "enabled": True,
                "rollout_percentage": 100,
                "roles": [],
                "description": "Sprint 19: push channel and delivery queue.",
            },
        )
        FeatureFlag.objects.update_or_create(
            key="agent.conversational_tools",
            scope="global",
            defaults={
                "enabled": True,
                "rollout_percentage": 100,
                "roles": [],
                "description": "Sprint 19: MCP tool surface (server is Sprint 21).",
            },
        )

        offering = self.offering_cs101

        # ── discussion ──────────────────────────────────────────────────────
        discussion = self._upsert_conversation(
            kind=Conversation.Kind.DISCUSSION,
            title="Stalling and spin recovery — questions",
            description="Ask anything about the circuit work; Grace answers what is asked most.",
            offering=offering,
            author=self.instructor,
            description_line="Lift off, decelerate, coordinate, power — then "
            "the stall break depends on airspeed, not attitude.",
        )
        create_post(
            conversation=discussion,
            author=self.student1,
            body=f"On the left-hand stall break, do we lower the nose first or "
            f"the power? @{self.instructor.email.split('@')[0]} asked this "
            f"in the briefing and I want to be sure I heard it right.",
        )
        create_post(
            conversation=discussion,
            author=self.instructor,
            body="Power first, then nose. The aeroplane needs to be above the "
            "critical angle before you trade altitude for it — the "
            "straightforward recovery is a power reduction, not a pull.",
        )

        # ── blog (staff-authored) ───────────────────────────────────────────
        blog = self._upsert_conversation(
            kind=Conversation.Kind.BLOG,
            title="What examiners actually look for",
            description="Notes from the last two check flights.",
            offering=offering,
            author=self.instructor,
            description_line="Three things decide a pass: energy management, "
            "a stabilised approach, and saying what you are "
            "doing out loud.",
        )
        create_post(
            conversation=blog,
            author=self.instructor,
            body="If you narrate your intentions — 'speed coming "
            "through, power reducing, rolling out' — the examiner "
            "can help you, and the standard becomes a conversation "
            "rather than an interrogation.",
        )

        # ── journal (private to its author + staff) ─────────────────────────
        self._upsert_conversation(
            kind=Conversation.Kind.JOURNAL,
            title="student1 — weekly flight log reflection",
            description="Personal reflections after each sortie.",
            offering=offering,
            author=self.student1,
            description_line="Thursday's circuit: two holds were flown too "
            "fast and the instructor noticed both. Slowing "
            "earlier is the whole lesson.",
        )

        # ── wiki, with history ──────────────────────────────────────────────
        wiki = self._upsert_conversation(
            kind=Conversation.Kind.WIKI,
            title="Stall recovery — ground school notes",
            description="Collaborative notes; every save is a numbered revision.",
            offering=offering,
            author=self.instructor,
            description_line="Power reduction first. The nose follows the "
            "airspeed, never the other way round.",
        )
        if not wiki.revisions.exists():
            save_revision(
                conversation=wiki,
                user=self.instructor,
                title="Stall recovery — ground school notes",
                body="# Stall recovery\n\n1. Reduce power.\n2. Lower the nose.\n"
                "3. Recover when the horn stops.",
                summary="First pass of the notes",
            )
            save_revision(
                conversation=wiki,
                user=self.instructor,
                title="Stall recovery — ground school notes",
                body="# Stall recovery\n\n1. Reduce power **first** — the "
                "aeroplane has to be above the critical angle before you "
                "trade altitude for it.\n2. Lower the nose to the "
                "stall-speed margin.\n3. Recover when the horn stops; "
                "recover from the roll if one develops.\n4. Not from the "
                "secondary stall — power to idle, hold, then break it.",
                summary="Added the secondary-stall case",
            )
            restore_revision(conversation=wiki, user=self.instructor, number=1)

        # ── tenant-wide calendar events ─────────────────────────────────────
        # A holiday and an exam period, so the unified calendar has events for
        # a student who is in no course at all (read-only accessors).
        today = timezone.now()
        from academic.models.calendar import CalendarEvent

        for title, event_type, colour, offset_days, all_day in (
            ("Exam week", "exam", "#dc2626", 21, True),
            ("Spring bank holiday", "holiday", "#22c55e", 35, True),
            ("Ground school open day", "other", "#0ea5e9", 12, False),
        ):
            when = (today + timedelta(days=offset_days)).replace(
                hour=9 if not all_day else 0,
                minute=0,
                second=0,
                microsecond=0,
            )
            CalendarEvent.objects.get_or_create(
                tenant_wide=True,
                title=title,
                event_type=event_type,
                start_datetime=when,
                defaults={
                    "end_datetime": when + (timedelta(days=1) if all_day else timedelta(hours=4)),
                    "all_day": all_day,
                    "color": colour,
                    "created_by": self.admin_user,
                },
            )

        # ── notification preferences ────────────────────────────────────────
        # student1: push off entirely, and a quiet window on conversations.
        # student2: push on with a registered device.
        # The contrast is the point — the settings page has to show both.
        NotificationPreference.objects.get_or_create(
            user=self.student1,
            category="calendar",
            channel="push",
            defaults={"is_enabled": False},
        )
        NotificationPreference.objects.get_or_create(
            user=self.student1,
            category="conversation",
            channel="email",
            defaults={
                "is_enabled": True,
                "quiet_start": time(22, 0),
                "quiet_end": time(6, 0),
            },
        )
        NotificationPreference.objects.get_or_create(
            user=self.student1,
            category="system",
            channel="sms",
            defaults={"is_enabled": False},
        )
        PushDevice.objects.get_or_create(
            user=self.student2,
            token="seed-device-student2",
            defaults={"platform": PushDevice.Platform.IOS, "app_version": "1.0.0"},
        )

        # One student switched a source off, so the calendar's own filter has
        # something to show.
        CalendarSubscription.objects.get_or_create(
            user=self.student1,
            source="schedule",
            defaults={"is_enabled": False},
        )

    def _upsert_conversation(self, *, kind, title, description, offering, author, description_line):
        """
        Get-or-create one conversation and return it.

        Idempotent: the seed runs repeatedly against the same schema, and a
        plain ``create`` would raise on the second run — or, worse, silently
        accumulate duplicates if the uniqueness check were loosened later.
        """

        from collaboration.models import Conversation

        conversation = Conversation.objects.filter(
            kind=kind,
            title=title,
            course_offering=offering,
        ).first()
        if conversation is None:
            conversation = Conversation.objects.create(
                kind=kind,
                title=title,
                description=description,
                course_offering=offering,
                author=author,
            )
        # Exactly one seeded post, so the second run does not double the thread.
        if not conversation.posts.exists():
            from collaboration.conversations import create_post

            create_post(conversation=conversation, author=author, body=description_line)
        return conversation

    # ── Phase 4 Sprint 20 ──────────────────────────────────────────────
    def _seed_standards(self):
        """
        Turn the four standards flags on, and seed one package of each kind.

        The flags are the point: every capability in this sprint is dark by
        default, so without a seeded flag row a reviewer opening the app finds
        four features that appear not to exist. Seeding a disabled row for
        ``standards.scorm`` alongside the enabled ones would also be honest about
        the off-path, but the off-path is covered by tests instead — every view
        has a flag-off test asserting 403 *carrying the flag key*.

        Packages are ``get_or_create``-shaped so a second run changes nothing.
        """
        from academic.models.integrations import SCORMPackage
        from ai.models import FeatureFlag
        from standards import cmi
        from standards.models import ScormRuntime

        for key in (
            "standards.scorm",
            "standards.cmi5",
            "standards.aicc",
            "standards.xapi",
            "standards.tools",
        ):
            FeatureFlag.objects.update_or_create(
                key=key,
                scope="global",
                defaults={
                    "enabled": True,
                    "rollout_percentage": 100,
                    "roles": [],
                    "description": "Phase 4 Sprint 20",
                },
            )

        course = self.offering_cs101.course
        specs = (
            ("Stall recognition", "1.2"),
            ("Radio navigation", "2004"),
            ("Instrument scan", "cmi5"),
        )
        for title, version in specs:
            SCORMPackage.objects.get_or_create(
                course=course,
                title=title,
                defaults={"version": version, "launch_file": "index.html"},
            )

        # One in-flight 2004 attempt with a bookmark, so the resume path has
        # something real to resume rather than only being exercised in tests.
        package, _ = SCORMPackage.objects.get_or_create(
            course=course,
            title="Radio navigation",
            defaults={"version": "2004", "launch_file": "index.html"},
        )

        runtime, created = ScormRuntime.objects.get_or_create(
            package=package,
            student=self.student1,
            attempt_number=1,
            defaults={
                "version": cmi.SCORM_2004,
                "completion_status": "incomplete",
                "success_status": "unknown",
                "mode": ScormRuntime.Mode.NORMAL,
                "entry": ScormRuntime.Entry.AB_INITIO,
                "initialized": True,
                "lms_student_id": str(self.student1.pk),
                "student_name": self.student1.get_full_name(),
                "suspend_data": '{"bookmark":"approach-plates"}',
                "location": "module-3",
            },
        )
        if created:
            self.stdout.write("  seeded one resumable SCORM 2004 attempt")

        self._seed_tool_connectors()

    def _seed_tool_connectors(self):
        """
        One row per vendor, and **only one of them authorised**.

        The unauthorised rows are the interesting part. With every vendor
        authorised, the refusal path — the whole point of the adapters — has
        nothing to refuse, and a reviewer poking the UI sees a list of
        integrations that appear to work. Leaving Drive, Panopto, M365 and
        Turnitin dark lets the 403 that names the vendor and the remediation be
        exercised by hand, which is how the Sprint 19 CalDAV defect was found.
        """
        from standards.models import ToolConnector, ToolConnectorLink

        specs = (
            # (provider_key, kind, authorised)
            ("gdrive", ToolConnector.Kind.DOCUMENT_LIBRARY, True),
            ("panopto", ToolConnector.Kind.VIDEO_LIBRARY, False),
            ("microsoft365", ToolConnector.Kind.DOCUMENT_LIBRARY, False),
            ("turnitin", ToolConnector.Kind.ORIGINALITY, False),
        )
        for provider_key, kind, authorised in specs:
            connector, _ = ToolConnector.objects.get_or_create(
                provider_key=provider_key,
                defaults={"kind": kind, "is_authorised": authorised},
            )
            # Drive is scoped to CS101 only, so the "authorised but not linked
            # here" 404 is reachable by hand as well as in tests.
            if provider_key == "gdrive":
                ToolConnectorLink.objects.get_or_create(
                    connector=connector,
                    course_offering=self.offering_cs101,
                )

    def _seed_mcp(self):
        """
        Sprint 21: the MCP flag row exists but ships **dark**.

        Every other seeded flag is on because the feature is meant to be
        found; the agent door is on only when somebody decides to open it —
        the seed's job is to make the decision *possible*, not taken.
        """
        from ai.models import FeatureFlag

        FeatureFlag.objects.update_or_create(
            key="mcp.server",
            scope="global",
            defaults={
                "enabled": False,
                "rollout_percentage": 100,
                "roles": [],
                "description": "Phase 4 Sprint 21: MCP server & agent exposure",
            },
        )

    def _seed_sprint24(self):
        """
        Sprint 24: the pilot-exposure flags exist but ship **dark**, same
        posture as mcp.server — the seed's job is to make enabling a
        decision, not to take it.
        """
        from ai.models import FeatureFlag

        dark_flags = {
            "reports.regulatory_audit": ("Phase 4 Sprint 24: regulator audit-report submissions"),
            "certificates.anchoring": ("Phase 4 Sprint 24: certificate content anchoring"),
            "flightrecords.offline_sync": ("Phase 4 Sprint 24: offline flight-record capture sync"),
        }
        for key, description in dark_flags.items():
            FeatureFlag.objects.update_or_create(
                key=key,
                scope="global",
                defaults={
                    "enabled": False,
                    "rollout_percentage": 100,
                    "roles": [],
                    "description": description,
                },
            )

    def _seed_aviatolms_accounts(self):
        """Seed the aviatolms.com accounts the Playwright suites assert on."""
        self.superadmin, _ = CustomUser.objects.update_or_create(
            email="superadmin@aviatolms.com",
            defaults={
                "first_name": "Platform",
                "last_name": "Superuser",
                "is_staff": True,
                "is_active": True,
                "role": "platform_admin",
            },
        )
        self.superadmin.set_password("admin123")
        self.superadmin.save()

        self.uicheck_admin, _ = CustomUser.objects.update_or_create(
            email="uicheck_admin@aviatolms.com",
            defaults={
                "first_name": "UI",
                "last_name": "Check Admin",
                "is_staff": True,
                "is_active": True,
                "role": "institution_admin",
            },
        )
        self.uicheck_admin.set_password("UiCheck123!")
        self.uicheck_admin.save()

        self.uicheck_instructor, _ = CustomUser.objects.update_or_create(
            email="uicheck_instructor@aviatolms.com",
            defaults={
                "first_name": "UI",
                "last_name": "Check Instructor",
                "is_staff": True,
                "is_active": True,
                "role": "instructor",
            },
        )
        self.uicheck_instructor.set_password("UiCheck123!")
        self.uicheck_instructor.save()

    def _print_summary(self):
        from aviation.licensing_models import (
            ComplianceRequirement,
            MedicalCertificate,
            PilotLicense,
            TypeRating,
        )
        from aviation.qms_models import (
            ComplianceAudit,
            ComplianceFinding,
            CorrectiveAction,
            SafetyRiskEntry,
        )
        from operations.classroom_models import Classroom, ClassroomBooking
        from operations.instructor_models import (
            ClassroomInstructorAssignment,
            InstructorAbsence,
            InstructorAvailabilityWindow,
        )

        sep = "-" * 60
        self.stdout.write("")
        self.stdout.write(sep)
        self.stdout.write("Seed Data Summary")
        self.stdout.write(sep)
        self.stdout.write(f"  Institution:  {self.institution.name}")
        self.stdout.write(f"  Department:   {self.department.code} - {self.department.name}")
        self.stdout.write(f"  Program:      {self.program.code} - {self.program.name}")
        self.stdout.write(
            f"  Grading:      {self.scale.name} ({GradePoint.objects.filter(grading_scale=self.scale).count()} grade points)"
        )
        self.stdout.write(f"  Session:      {self.session.name}")
        self.stdout.write(
            f"  Term:         {self.term.name} ({self.term.start_date} - {self.term.end_date})"
        )
        self.stdout.write(f"  Courses:      {Course.objects.count()}")
        self.stdout.write(f"  Offerings:    {CourseOffering.objects.count()}")
        self.stdout.write(
            f"  Users:        {CustomUser.objects.filter(is_global_user=False).count()}"
        )
        self.stdout.write(f"  Enrollments:  {Enrollment.objects.count()}")
        self.stdout.write(f"  Assessments:  {AssessmentComponent.objects.count()}")
        self.stdout.write(f"  Scores:       {ScoreEntry.objects.count()}")
        self.stdout.write(f"  Grades:       {GradeRecord.objects.count()}")
        self.stdout.write(f"  Audits:       {ComplianceAudit.objects.count()}")
        self.stdout.write(
            f"  Findings:     {ComplianceFinding.objects.count()} "
            f"({CorrectiveAction.objects.count()} corrective actions)"
        )
        self.stdout.write(f"  Safety risks: {SafetyRiskEntry.objects.count()}")
        self.stdout.write(
            f"  Licences:     {PilotLicense.objects.count()} licences / "
            f"{MedicalCertificate.objects.count()} medicals / "
            f"{TypeRating.objects.count()} type ratings"
        )
        self.stdout.write(f"  Requirements: {ComplianceRequirement.objects.count()}")
        policy = AIDataPolicy.objects.filter(institution__isnull=True).first()
        self.stdout.write(
            f"  AI policy:     {', '.join(policy.regions) if policy else 'not set'}"
            f"{' · self-hosted only' if policy and policy.self_hosted_only else ''}"
        )
        self.stdout.write(f"  AI calls:      {AIInvocationLog.objects.count()}")
        self.stdout.write(
            f"  Classrooms:    {Classroom.objects.count()} rooms "
            f"({ClassroomBooking.objects.filter(status='scheduled').count()} "
            f"scheduled sessions)"
        )
        self.stdout.write(
            f"  Instructors:   {InstructorAvailabilityWindow.objects.count()} "
            f"availability windows ({InstructorAbsence.objects.count()} absences, "
            f"{ClassroomInstructorAssignment.objects.count()} staffing assignments)"
        )
        from aviation.simulator_models import (
            Simulator,
            SimulatorMaintenance,
            SimulatorSession,
        )

        self.stdout.write(
            f"  Simulators:    {Simulator.objects.count()} units "
            f"({SimulatorMaintenance.objects.count()} maintenance records, "
            f"{SimulatorSession.objects.count()} logged sessions)"
        )
        from aviation.certificate_models import (
            Certificate,
            CertificateRun,
            CertificateTemplate,
        )

        self.stdout.write(
            f"  Certificates:  {CertificateRun.objects.count()} runs "
            f"({Certificate.objects.count()} issued, "
            f"{CertificateTemplate.objects.count()} templates)"
        )
        from lti.models_live import LiveAttendance as _LA
        from lti.models_live import LiveSession as _LS

        self.stdout.write(
            f"  Live classes:  {_LS.objects.count()} sessions "
            f"({_LA.objects.count()} launches recorded)"
        )
        from ai.models import FeatureFlag as _FF

        self.stdout.write(
            f"  Feature flags: {_FF.objects.count()} (sprint-24 pilot flags shipped dark)"
        )
        from ai.ops_models import (
            AIContentDraft as _CD,
        )
        from ai.ops_models import (
            AIFeatureRoute as _FR,
        )
        from ai.ops_models import (
            AIIncident as _AI,
        )
        from ai.ops_models import (
            TutorConversation as _TC,
        )

        self.stdout.write(
            f"  AI operations: {_FR.objects.count()} routes, "
            f"{AIBudget.objects.count()} budgets, {_AI.objects.count()} incidents, "
            f"{_TC.objects.count()} tutor threads, {_CD.objects.count()} drafts"
        )
        self.stdout.write("")
        self.stdout.write("Test accounts (password shown in parentheses):")
        for line in display_lines():
            self.stdout.write(line)
        self.stdout.write(sep)
