"""
Model registry for the operations app (Phase 3).

Django discovers models through ``<app>.models``; the definitions themselves
live in focused modules — ``classroom_models`` today, then instructor
availability, simulators and live sessions — and are re-exported here so
migrations and the admin find them.
"""

from __future__ import annotations

# 1. Classrooms and room bookings (Sprint 13)
from operations.classroom_models import Classroom, ClassroomBooking  # noqa: F401

# 2. Instructor availability, absence and classroom assignment (Sprint 14)
from operations.instructor_models import (  # noqa: F401,E402
    ClassroomInstructorAssignment,
    InstructorAbsence,
    InstructorAvailabilityWindow,
)
