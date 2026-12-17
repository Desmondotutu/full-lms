"""
Seed data for the newly added features (dev/live server) so they can be
exercised in the browser:

  - Course Map: a course with modules + content items, an enrolled student with
    some completed progress, and graded components so covered/remaining states
    are both visible.
  - Goals/Outcomes: a GoalSet with goals, aligned to the course's content item
    and assessment component.
  - In-app guidance: a tooltip + message targeting the course detail screen.
  - Course export: nothing extra needed (the course above is exportable).
  - Class Conversations: a class_conversation anchored to a content item.

Idempotent: safe to run twice.
"""

import logging
from datetime import time
from decimal import Decimal

from django.utils import timezone

logger = logging.getLogger(__name__)


def run():
    from academic.models import (
        AssessmentComponent,
        ContentItem,
        Course,
        CourseModule,
        CourseOffering,
        Department,
        Enrollment,
        Institution,
        Program,
        ScoreEntry,
    )
    from academic.models.content_delivery import ContentProgress
    from academic.models.goals import AssessmentGoalAlignment, ContentGoalAlignment, Goal, GoalSet
    from accounts.models import CustomUser
    from collaboration.models import Conversation
    from core_platform.dev_credentials import set_dev_password

    inst = Institution.objects.first()
    if inst is None:
        logger.warning("No institution exists; run seed_tenant_data first.")
        return

    # --- ensure an admin + instructor + student exist for auth/testing ---
    admin, _ = CustomUser.objects.get_or_create(
        email="admin@aviato.test",
        defaults={
            "role": "institution_admin",
            "first_name": "Admin",
            "last_name": "Aviato",
            "is_active": True,
        },
    )
    admin.role = "institution_admin"
    admin.is_active = True
    set_dev_password(admin)
    admin.save()

    instructor, _ = CustomUser.objects.get_or_create(
        email="instructor@aviato.test",
        defaults={
            "role": "instructor",
            "first_name": "Instructor",
            "last_name": "Aviato",
            "is_active": True,
        },
    )
    instructor.role = "instructor"
    instructor.is_active = True
    set_dev_password(instructor)
    instructor.save()

    student, _ = CustomUser.objects.get_or_create(
        email="student1@aviato.test",
        defaults={
            "role": "student",
            "first_name": "Student",
            "last_name": "One",
            "is_active": True,
        },
    )
    student.role = "student"
    student.is_active = True
    set_dev_password(student)
    student.save()

    # --- a course with modules/content, plus an offering ---
    Department.objects.filter(institution=inst).first()
    program = Program.objects.filter(institution=inst).first()
    course, created = Course.objects.get_or_create(
        institution=inst,
        code="TEST101",
        defaults={
            "title": "Test Course for New Features",
            "description": "Covers course map, goals, guidance.",
            "credits": 3,
            "level": "undergraduate",
            "program": program,
        },
    )
    if created and program:
        course.program = program
        course.save()

    offering = CourseOffering.objects.filter(course=course).first()
    term = None
    if offering is None:
        from academic.models import AcademicSession, Term

        session = AcademicSession.objects.filter(institution=inst).first()
        if session:
            term = Term.objects.filter(session=session).first()
        if term is None:
            today = timezone.localdate()
            term = Term.objects.create(
                session=session
                or AcademicSession.objects.create(
                    institution=inst,
                    name="AY25",
                    code="AY25",
                    start_date=today - timezone.timedelta(days=30),
                    end_date=today + timezone.timedelta(days=300),
                ),
                name="Term A",
                code="TERMA",
                start_date=today - timezone.timedelta(days=7),
                end_date=today + timezone.timedelta(days=120),
                registration_open=today - timezone.timedelta(days=7),
                registration_close=today + timezone.timedelta(days=30),
                add_deadline=today + timezone.timedelta(days=3),
                drop_deadline=today + timezone.timedelta(days=20),
                grade_submission_deadline=today + timezone.timedelta(days=130),
            )
        offering, _ = CourseOffering.objects.get_or_create(
            course=course,
            term=term,
            section="A1",
            defaults={"status": "open", "capacity": 40, "instructor": instructor},
        )
        if offering.instructor is None:
            offering.instructor = instructor
            offering.save()

    # --- published timetable ---
    # The course calendar's ``schedule`` source expands schedule_days across the
    # term, so an offering without one shows no classes at all. Seeded outside
    # the creation branch above: the offering already exists on a re-run, and
    # an empty timetable is exactly the gap this fills.
    if not offering.schedule_days:
        offering.schedule_days = "Mon, Wed"
        offering.schedule_start_time = time(14, 0)
        offering.schedule_end_time = time(15, 30)
        offering.location = "Ground School Room 2"
        offering.save(
            update_fields=[
                "schedule_days",
                "schedule_start_time",
                "schedule_end_time",
                "location",
            ]
        )

    # --- modules + content items ---
    m1, _ = CourseModule.objects.get_or_create(
        course=course,
        title="Module 1 — Intro",
        defaults={"order": 1, "is_published": True},
    )
    item1, _ = ContentItem.objects.get_or_create(
        module=m1,
        title="Reading 1",
        content_type="rich_text",
        defaults={"order": 1, "is_published": True, "body": "<p>Intro text</p>"},
    )
    item2, _ = ContentItem.objects.get_or_create(
        module=m1,
        title="Video 1",
        content_type="video_embed",
        defaults={"order": 2, "is_published": True, "video_url": "https://example.com/video"},
    )
    m2, _ = CourseModule.objects.get_or_create(
        course=course,
        title="Module 2 — Graded Quiz",
        defaults={"order": 2, "is_published": True},
    )
    item3, _ = ContentItem.objects.get_or_create(
        module=m2,
        title="Quiz 1",
        content_type="activity",
        defaults={"order": 1, "is_published": True, "activity_reference": "quiz-1"},
    )
    comp, _ = AssessmentComponent.objects.get_or_create(
        course_offering=offering,
        name="Quiz 1",
        defaults={"max_score": Decimal("100"), "weight": Decimal("100"), "order": 1},
    )

    # --- enrollment + progress (partially complete so map shows both) ---
    enrollment, _ = Enrollment.objects.get_or_create(
        student=student,
        course_offering=offering,
        defaults={"status": "active", "enrollment_source": "seed"},
    )
    # Complete module 1's items; leave module 2's quiz incomplete.
    ContentProgress.objects.get_or_create(
        enrollment=enrollment,
        content_item=item1,
        defaults={"completed_at": timezone.now()},
    )
    ContentProgress.objects.get_or_create(
        enrollment=enrollment,
        content_item=item2,
        defaults={"completed_at": timezone.now()},
    )
    # Submit the quiz so Module 2 becomes covered under option A.
    ScoreEntry.objects.get_or_create(
        student=student,
        component=comp,
        defaults={"earned_score": Decimal("85"), "status": "graded"},
    )

    # --- Goals / Outcomes ---
    goal_set, _ = GoalSet.objects.get_or_create(
        name="Course Outcomes — TEST101",
        institution=inst,
        defaults={"description": "Seeded goal set for testing."},
    )
    goal, _ = Goal.objects.get_or_create(
        goal_set=goal_set,
        code="G1",
        defaults={
            "statement": "Understand the core concepts.",
            "area": "Knowledge",
            "target_score": 70,
        },
    )
    ContentGoalAlignment.objects.get_or_create(goal=goal, content_item=item1)
    AssessmentGoalAlignment.objects.get_or_create(goal=goal, component=comp)

    # --- In-app guidance ---
    from communications.models import InAppGuidance

    InAppGuidance.objects.get_or_create(
        title="Course map help",
        kind="tooltip",
        screen=f"/courses/{course.id}",
        defaults={
            "content": "Use the Map tab to see covered vs remaining modules.",
            "selector": "[data-testid=map-tab]",
            "roles": [],
            "enabled": True,
            "created_by": admin,
        },
    )

    # --- Class conversation anchored to the content item ---
    conv, conv_created = Conversation.objects.get_or_create(
        kind=Conversation.Kind.CLASS_CONVERSATION,
        course_offering=offering,
        content_item=item1,
        defaults={
            "title": "Discuss Reading 1",
            "description": "Comment on the reading.",
            "author": instructor,
        },
    )

    print("Seed complete for TEST101:")
    print(f"  course={course.code} offering={offering.id} modules=[{m1.id},{m2.id}]")
    print(f"  items=[{item1.id},{item2.id},{item3.id}] comp={comp.id}")
    print(f"  enrollment={enrollment.id} student={student.email}")
    print(f"  goal_set={goal_set.id} goal={goal.id}")
    print(f"  guidance count={InAppGuidance.objects.count()}")
    print(f"  class_conversation={conv.id}")


if __name__ == "__main__":
    run()
