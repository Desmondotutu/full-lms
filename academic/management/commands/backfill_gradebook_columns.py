"""Backfill gradebook columns/scores for existing assignments & quizzes.

Assignments and assessments created before the gradebook-link fix have
no ``grade_component`` and their grades never reached the gradebook.
This idempotent command links a column to every assignment/assessment
and re-syncs already-graded work. Safe to run repeatedly.

    python manage.py backfill_gradebook_columns
"""
from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = "Link gradebook columns to assignments/assessments and re-sync grades."

    def handle(self, *args, **options):
        from academic.models import Assignment
        from academic.services.assignment_service import (
            _sync_gradebook,
            ensure_grade_component as ensure_assignment_component,
        )
        from assessment.models import Assessment
        from assessment.services.gradebook_sync import (
            ensure_grade_component as ensure_assessment_component,
            sync_attempt_to_gradebook,
        )

        assignments = 0
        for assignment in Assignment.objects.select_related("offering").all():
            ensure_assignment_component(assignment)
            for grade in assignment.grades.select_related(
                "student", "submission",
            ).all():
                if grade.final_grade is None or grade.submission is None:
                    continue
                _sync_gradebook(
                    assignment, [grade], grade.submission,
                    grade.grader, grade.marked_at,
                )
            assignments += 1

        assessments = 0
        attempts = 0
        for assessment in Assessment.objects.select_related(
            "course_offering",
        ).all():
            ensure_assessment_component(assessment)
            seen_students = set()
            for attempt in assessment.attempts.filter(
                is_preview=False, percentage__isnull=False,
            ).order_by("attempt_number", "id"):
                if attempt.student_id in seen_students:
                    continue
                seen_students.add(attempt.student_id)
                sync_attempt_to_gradebook(attempt)
                attempts += 1
            assessments += 1

        self.stdout.write(self.style.SUCCESS(
            f"Linked {assignments} assignment(s), {assessments} "
            f"assessment(s); re-synced {attempts} student score(s)."
        ))
