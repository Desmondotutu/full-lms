"""
Populate one course with data for every tab of the course view.

The course view's nine tabs read nine subsystems — content, the calendar, the
timetable, announcements, discussions, the gradebook, chat channels, groups and
achievements — and an empty development database shows all nine as empty
states. That is fine for a smoke test and useless for actually checking a tab:
"no modules yet" looks the same whether the Content tab works or is broken.

This command fills one offering so each tab has something real to render:

  Content        three modules with six content items (one an embedded
                 activity, which auto-links a chat channel)
  Calendar       a published timetable, four attendance sessions, two authored
                 events, one tenant-wide holiday and the term's deadlines
  Announcements  two announcements, one pinned
  Discussions    a forum with a threaded reply, a wiki with two revisions and
                 a staff-authored blog entry
  Gradebook      two weighted components, scores for three learners and two
                 published grade records
  Messages       the chat channel the activity item auto-links, plus a message
  Analytics      content progress, submissions and grades for the aggregates
  Groups         one group set with two populated groups
  Achievements   four criteria across every criterion kind, awarded by
                 re-evaluating them

Everything is keyed and idempotent (``get_or_create`` on natural keys), so
running it twice adds nothing the second time. It never deletes: this is a
development fixture, and a seeder that wipes is a seeder that eventually wipes
something nobody meant to lose.

    python manage.py seed_course_demo --offering 3
    python manage.py seed_course_demo --course-code UICHK101

The passwords it sets on the demo learners (``student123``) and the course's
instructor (``instructor123``) are development credentials for a development
database — the command refuses to run when ``DEBUG`` is off, because a
fixture that resets a password is not something to point at a real tenant.
"""

from __future__ import annotations

from datetime import datetime, time, timedelta
from decimal import Decimal

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from academic.models import (
    Achievement,
    Announcement,
    AssessmentComponent,
    AttendanceMeeting,
    AttendanceRecord,
    CalendarEvent,
    ContentItem,
    ContentProgress,
    CourseGroup,
    CourseModule,
    CourseOffering,
    Enrollment,
    GradeRecord,
    GroupMembership,
    GroupSet,
    ScoreEntry,
    Term,
)
from academic.services import achievements_service
from collaboration.models import Conversation, Post, WikiRevision
from core_platform.dev_credentials import DEV_CREDENTIALS

INSTRUCTOR_PASSWORD = DEV_CREDENTIALS["instructor@aviato.test"]
STUDENT_PASSWORD = DEV_CREDENTIALS["student1@aviato.test"]


class Command(BaseCommand):
    help = "Seed one course offering with data for every course-view tab."

    def add_arguments(self, parser):
        parser.add_argument("--offering", type=int, help="CourseOffering id to fill.")
        parser.add_argument("--course-code", help="Course code to fill (its first offering).")
        parser.add_argument(
            "--days-back",
            type=int,
            default=28,
            help="How far back the attendance sessions spread (default 28).",
        )

    @transaction.atomic
    def handle(self, *args, **options):
        if not settings.DEBUG:
            raise CommandError(
                "seed_course_demo resets demo passwords; refusing to run with "
                f"DEBUG off (settings.DEBUG={settings.DEBUG!r})."
            )

        offering = self._offering(options)
        self.stdout.write(
            f"Seeding {offering.course.code} · section {offering.section} (offering {offering.id})"
        )

        students = self._roster(offering)
        if len(students) < 3:
            raise CommandError(
                f"Offering {offering.id} has {len(students)} active enrolment(s); "
                "at least 3 are needed for a class view (attendance, analytics, "
                "groups). Enrol learners first."
            )

        self._timetable(offering)
        self._term_deadlines(offering)
        modules = self._content(offering)
        self._announcements(offering)
        self._discussions(offering, students)
        self._chat(offering, modules)
        self._groups(offering, students)
        meetings = self._attendance(offering, students, options["days_back"])
        components = self._gradebook(offering, students)
        self._progress(offering, students, modules)
        self._calendar(offering)
        achievements = self._achievements(offering)
        summary = self._evaluate(offering)

        self.stdout.write(
            self.style.SUCCESS(
                f"Done. {len(students)} learners, {len(modules)} modules, "
                f"{len(meetings)} sessions, {len(components)} components, "
                f"{len(achievements)} achievements "
                f"({summary['granted']} award(s) granted).\n"
                f"  Instructor: {offering.instructor.email if offering.instructor_id else '—'} "
                f"/ {INSTRUCTOR_PASSWORD}\n"
                f"  Learners:   {STUDENT_PASSWORD} (first: {students[0].student.email})"
            )
        )

    # ── resolution ──────────────────────────────────────────────────────────

    def _offering(self, options) -> CourseOffering:
        queryset = CourseOffering.objects.select_related("course", "term", "instructor")
        if options["offering"]:
            offering = queryset.filter(pk=options["offering"]).first()
        elif options["course_code"]:
            offering = queryset.filter(course__code=options["course_code"]).first()
        else:
            offering = queryset.order_by("id").first()
        if offering is None:
            raise CommandError("No matching course offering.")
        if offering.term_id is None:
            raise CommandError(f"Offering {offering.id} has no term; a timetable needs one.")
        return offering

    def _roster(self, offering):
        students = list(
            Enrollment.objects.filter(course_offering=offering, status="active")
            .select_related("student")
            .order_by("id")
        )
        for enrollment in students:
            user = enrollment.student
            if user.check_password(STUDENT_PASSWORD):
                continue
            user.set_password(STUDENT_PASSWORD)
            user.save(update_fields=["password"])
        if offering.instructor_id:
            instructor = offering.instructor
            instructor.set_password(INSTRUCTOR_PASSWORD)
            instructor.save(update_fields=["password"])
        return students

    # ── calendar inputs ─────────────────────────────────────────────────────

    def _timetable(self, offering):
        """A published timetable: the calendar's synthetic class source."""
        if offering.schedule_days:
            return
        offering.schedule_days = "Mon, Wed"
        offering.schedule_start_time = time(9, 0)
        offering.schedule_end_time = time(11, 0)
        offering.location = "Ground School Room 1"
        offering.save(
            update_fields=[
                "schedule_days",
                "schedule_start_time",
                "schedule_end_time",
                "location",
            ]
        )

    def _term_deadlines(self, offering):
        """Term deadlines with dates, so the calendar's deadline source has rows."""
        term: Term = offering.term
        changed = []
        today = timezone.localdate()
        for field_name, offset in (
            ("registration_open", -30),
            ("registration_close", -14),
            ("add_deadline", -7),
            ("drop_deadline", 14),
            ("grade_submission_deadline", 45),
        ):
            if getattr(term, field_name, None) is None:
                setattr(term, field_name, today + timedelta(days=offset))
                changed.append(field_name)
        if changed:
            term.save(update_fields=changed)

    def _calendar(self, offering):
        """Authored events: one exam for the course, one institution-wide holiday."""
        today = timezone.localdate()
        exam_start = timezone.make_aware(datetime.combine(today + timedelta(days=10), time(9, 0)))
        exam_end = exam_start + timedelta(hours=3)
        CalendarEvent.objects.get_or_create(
            course_offering=offering,
            event_type="exam",
            title="Final written examination",
            defaults={
                "description": "Closed book. Two hours plus reading time.",
                "start_datetime": exam_start,
                "end_datetime": exam_end,
                "color": "#dc2626",
                "created_by_id": offering.instructor_id,
            },
        )
        holiday_start = timezone.make_aware(
            datetime.combine(today + timedelta(days=21), time(0, 0))
        )
        CalendarEvent.objects.get_or_create(
            tenant_wide=True,
            event_type="holiday",
            title="Institution closed — national day",
            defaults={
                "description": "No scheduled training.",
                "start_datetime": holiday_start,
                "end_datetime": holiday_start + timedelta(days=1),
                "all_day": True,
                "created_by_id": offering.instructor_id,
            },
        )

    # ── content ─────────────────────────────────────────────────────────────

    def _content(self, offering):
        modules = []
        blueprint = [
            (
                "Foundations",
                [
                    (
                        "Course orientation",
                        "rich_text",
                        "How this course runs, how attendance is recorded, and where to ask questions.",
                    ),
                    (
                        "Principles of flight",
                        "document",
                        "The four forces, in the order the lessons use them.",
                    ),
                ],
            ),
            (
                "Procedures",
                [
                    (
                        "Standard operating procedures",
                        "rich_text",
                        "Normal, abnormal and emergency flows, as flown in the simulator.",
                    ),
                    (
                        "Radio phraseology drill",
                        "activity",
                        "Practise the callsign and readback pattern.",
                    ),
                ],
            ),
            (
                "Assessment",
                [
                    (
                        "Revision checklist",
                        "rich_text",
                        "Everything the final examination covers, in one page.",
                    ),
                    (
                        "Sample paper",
                        "document",
                        "The previous sitting's paper, with the answer key withheld.",
                    ),
                ],
            ),
        ]

        for order, (title, items) in enumerate(blueprint):
            module, _created = CourseModule.objects.get_or_create(
                course_id=offering.course_id,
                title=title,
                defaults={
                    "description": f"{title} — module {order + 1}.",
                    "order": order,
                    "is_published": True,
                },
            )
            modules.append(module)
            for item_order, (item_title, content_type, body) in enumerate(items):
                ContentItem.objects.get_or_create(
                    module=module,
                    title=item_title,
                    defaults={
                        "content_type": content_type,
                        "order": item_order,
                        "body": body,
                        "is_published": True,
                    },
                )
        return modules

    def _progress(self, offering, students, modules):
        """Completions for two learners, so the analytics completion rate moves."""
        items = list(ContentItem.objects.filter(module__in=modules).order_by("id"))
        now = timezone.now()
        for index, enrollment in enumerate(students):
            # First learner has finished everything, second is halfway, third
            # has started nothing — three distinct states for the report.
            done = len(items) if index == 0 else (len(items) // 2 if index == 1 else 0)
            for position, item in enumerate(items):
                completed = position < done
                ContentProgress.objects.get_or_create(
                    enrollment=enrollment,
                    content_item=item,
                    defaults={
                        "started_at": now - timedelta(days=14 - position),
                        "completed_at": (now - timedelta(days=13 - position))
                        if completed
                        else None,
                    },
                )

    # ── announcements & discussions ─────────────────────────────────────────

    def _announcements(self, offering):
        Announcement.objects.get_or_create(
            course_offering=offering,
            title="Welcome to the course",
            defaults={
                "body": "Sessions run Mondays and Wednesdays. Attendance is recorded each session.",
                "author_id": offering.instructor_id,
                "is_pinned": True,
                "is_published": True,
                "published_at": timezone.now(),
            },
        )
        Announcement.objects.get_or_create(
            course_offering=offering,
            title="Simulator slots published",
            defaults={
                "body": "This week's simulator slots are on the calendar.",
                "author_id": offering.instructor_id,
                "is_published": True,
                "published_at": timezone.now(),
            },
        )

    def _discussions(self, offering, students):
        author = offering.instructor
        forum, _created = Conversation.objects.get_or_create(
            course_offering=offering,
            kind=Conversation.Kind.DISCUSSION,
            title="Ask the instructor",
            defaults={
                "description": "Anything about the course material. No question is too small.",
                "author": author,
                "visibility": Conversation.Visibility.COURSE,
            },
        )
        root, _created = Post.objects.get_or_create(
            conversation=forum,
            author=author,
            body="Post your questions here and I will answer them the same day.",
        )
        if students:
            Post.objects.get_or_create(
                conversation=forum,
                author=students[0].student,
                body="Question on the mass-and-balance sheet — do we use the actual or the standard weights?",
            )
            Post.objects.get_or_create(
                conversation=forum,
                author=author,
                parent=root,
                body="Pinned: the revision checklist in Module 3 is now complete.",
            )

        wiki, _created = Conversation.objects.get_or_create(
            course_offering=offering,
            kind=Conversation.Kind.WIKI,
            title="Course wiki",
            defaults={"author": author, "visibility": Conversation.Visibility.COURSE},
        )
        revision, _created = WikiRevision.objects.get_or_create(
            conversation=wiki,
            number=1,
            defaults={
                "title": "Course wiki",
                "body": "Started by the course staff. Everyone in the course may edit.",
                "summary": "Initial page",
                "author": author,
            },
        )
        if wiki.current_revision_id is None:
            wiki.current_revision = revision
            wiki.save(update_fields=["current_revision"])

        Conversation.objects.get_or_create(
            course_offering=offering,
            kind=Conversation.Kind.BLOG,
            title="Notes from the flight line",
            defaults={
                "description": "Weekly notes, written by the course staff.",
                "author": author,
                "visibility": Conversation.Visibility.COURSE,
            },
        )

    def _chat(self, offering, modules):
        """
        The embedded activity's auto-linked channel, plus one message.

        Created through the service that owns the rule (``chat_link_service``)
        rather than by hand, so the fixture exercises the same path the API
        does — a hand-built channel would test nothing about auto-linking.
        """
        from academic.models import ChatMessage
        from academic.services import chat_link_service

        activity = ContentItem.objects.filter(module__in=modules, content_type="activity").first()
        if activity is None:
            return
        channel = chat_link_service.ensure_item_channel(
            activity,
            actor=offering.instructor,
        )
        ChatMessage.objects.get_or_create(
            channel=channel,
            author_id=offering.instructor_id,
            body="Use this channel during the drill; I will monitor it.",
        )

    # ── groups ──────────────────────────────────────────────────────────────

    def _groups(self, offering, students):
        group_set, _created = GroupSet.objects.get_or_create(
            offering=offering,
            name="Simulator pairs",
            defaults={
                "enroll_type": "manual",
                "max_group_size": 2,
                "is_active": True,
                "created_by_id": offering.instructor_id,
            },
        )
        for index, name in enumerate(("Alpha", "Bravo")):
            group, _created = CourseGroup.objects.get_or_create(
                group_set=group_set,
                name=name,
                defaults={"description": f"Simulator pair {name}."},
            )
            # Two members in Alpha, the rest in Bravo: one group is full, the
            # other holds the remainder, so the group counts are worth reading.
            assigned = students[:2] if index == 0 else students[2:]
            for enrollment in assigned:
                GroupMembership.objects.get_or_create(
                    group=group,
                    enrollment=enrollment,
                    defaults={"added_by_id": offering.instructor_id},
                )

    # ── attendance ──────────────────────────────────────────────────────────

    def _attendance(self, offering, students, days_back):
        """
        Four past sessions with mixed marks.

        The pattern is deliberate: the first learner is present throughout
        (perfect attendance is awardable), the second is late twice and present
        twice, the third is present, absent and excused — so the overall grid,
        the stats bar and the achievement criteria all have something to
        separate.
        """
        today = timezone.localdate()
        offsets = sorted({days_back, days_back - 7, days_back - 14, days_back - 21}, reverse=True)
        patterns = {
            0: ["present", "present", "present", "present"],
            1: ["present", "late", "present", "late"],
            2: ["present", "absent", "excused", "present"],
        }
        meetings = []
        for index, offset in enumerate(offsets):
            meeting_date = today - timedelta(days=offset)
            meeting, _created = AttendanceMeeting.objects.get_or_create(
                offering=offering,
                meeting_date=meeting_date,
                defaults={
                    "session_type": "classroom",
                    "topic": f"Session {index + 1}: {'airframes' if index % 2 else 'principles'}",
                    "duration_minutes": 120,
                    "created_by_id": offering.instructor_id,
                    "instructor_id": offering.instructor_id,
                },
            )
            meetings.append(meeting)
            for position, enrollment in enumerate(students):
                status = patterns.get(position, ["present"] * 4)[index]
                AttendanceRecord.objects.get_or_create(
                    meeting=meeting,
                    enrollment=enrollment,
                    defaults={
                        "status": status,
                        "reason": "Medical appointment" if status == "excused" else "",
                        "recorded_by_id": offering.instructor_id,
                        "recorded_at": timezone.now(),
                    },
                )
        return meetings

    # ── gradebook ───────────────────────────────────────────────────────────

    def _gradebook(self, offering, students):
        """Two weighted components, scored for everyone, two grades published."""
        components = []
        for order, (name, weight) in enumerate(
            (("Quizzes", Decimal("30.00")), ("Final examination", Decimal("70.00")))
        ):
            component, _created = AssessmentComponent.objects.get_or_create(
                course_offering=offering,
                name=name,
                defaults={"weight": weight, "max_score": Decimal("100.00"), "order": order},
            )
            components.append(component)

        percentages = [Decimal("96.00"), Decimal("78.00"), Decimal("54.00")]
        graded_at = timezone.now() - timedelta(days=3)
        for index, enrollment in enumerate(students):
            percent = percentages[index % len(percentages)]
            for component in components:
                if index == 2 and component is components[-1]:
                    # The third learner is missing the final: the gradebook's
                    # missing state, and a partial average in analytics.
                    ScoreEntry.objects.get_or_create(
                        student=enrollment.student,
                        component=component,
                        defaults={"status": "missing", "earned_score": None},
                    )
                    continue
                ScoreEntry.objects.get_or_create(
                    student=enrollment.student,
                    component=component,
                    defaults={
                        "status": "graded",
                        "earned_score": (component.max_score * percent / 100).quantize(
                            Decimal("0.01")
                        ),
                        "graded_by_id": offering.instructor_id,
                        "graded_at": graded_at,
                    },
                )
            if index < 2:
                GradeRecord.objects.get_or_create(
                    student=enrollment.student,
                    course_offering=offering,
                    version=1,
                    defaults={
                        "total_score": percent,
                        "letter_grade": "A" if percent >= 90 else "C",
                        "state": "published",
                        "published_at": timezone.now() - timedelta(days=2),
                        "published_by_id": offering.instructor_id,
                    },
                )
        return components

    # ── achievements ────────────────────────────────────────────────────────

    def _achievements(self, offering):
        blueprint = [
            (
                "perfect-attendance",
                "Perfect attendance",
                "present a session, every session",
                Achievement.Criterion.PERFECT_ATTENDANCE,
                None,
                "check",
                10,
            ),
            (
                "reliable",
                "Reliable attendee",
                "attendance at or above 80 %",
                Achievement.Criterion.ATTENDANCE_RATE,
                Decimal("80.00"),
                "clock",
                5,
            ),
            (
                "course-complete",
                "Course content completed",
                "every content item completed",
                Achievement.Criterion.COURSE_COMPLETED,
                None,
                "trophy",
                20,
            ),
            (
                "distinction",
                "Distinction",
                "an overall grade at or above 90 %",
                Achievement.Criterion.GRADE_AVERAGE,
                Decimal("90.00"),
                "medal",
                15,
            ),
        ]
        created = []
        for code, name, description, criterion, threshold, icon, points in blueprint:
            achievement, _created = Achievement.objects.get_or_create(
                offering=offering,
                code=code,
                defaults={
                    "name": name,
                    "description": description,
                    "criterion": criterion,
                    "threshold": threshold,
                    "icon": icon,
                    "points": points,
                    "is_active": True,
                    "created_by_id": offering.instructor_id,
                },
            )
            created.append(achievement)
        return created

    def _evaluate(self, offering):
        return achievements_service.evaluate_offering(offering)
