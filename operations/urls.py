"""
Operations API URLs (Phase 3).

Mounted under /api/operations/. Sprints 13 (classrooms) and 14 (instructor
availability) are live; the simulator and live-session routes arrive in
Sprints 15 and 17 and are appended here as each lands.
"""

from __future__ import annotations

from django.urls import include, path
from rest_framework.routers import DefaultRouter

from operations.classroom_views import (
    ClassroomAvailabilityView,
    ClassroomBookingViewSet,
    ClassroomConflictView,
    ClassroomViewSet,
    RoomCalendarView,
)
from operations.instructor_views import (
    ClassroomAssignmentDetailView,
    ClassroomAssignmentView,
    CoverageGapView,
    InstructorAbsenceViewSet,
    InstructorAvailabilityViewSet,
    InstructorBoardView,
    InstructorCommitmentsView,
    InstructorWorkloadView,
    UnifiedCalendarView,
)

router = DefaultRouter()
router.register("classrooms", ClassroomViewSet, basename="classroom")
router.register("classroom-bookings", ClassroomBookingViewSet, basename="classroom-booking")
router.register(
    "instructor-availability",
    InstructorAvailabilityViewSet,
    basename="instructor-availability",
)
router.register(
    "instructor-absences",
    InstructorAbsenceViewSet,
    basename="instructor-absence",
)

urlpatterns = [
    path("", include(router.urls)),
    # Flat aliases so the UI can read a panel without the viewset path.
    path(
        "rooms/<int:classroom_id>/availability/",
        ClassroomAvailabilityView.as_view(),
        name="classroom-availability",
    ),
    path("classroom-conflicts/", ClassroomConflictView.as_view(), name="classroom-conflicts"),
    path("room-calendar/", RoomCalendarView.as_view(), name="room-calendar"),
    # Sprint 14: who can teach, when, and with what duty standing.
    path("instructor-board/", InstructorBoardView.as_view(), name="instructor-board"),
    path(
        "instructors/<int:instructor_id>/workload/",
        InstructorWorkloadView.as_view(),
        name="instructor-workload",
    ),
    path(
        "instructors/<int:instructor_id>/commitments/",
        InstructorCommitmentsView.as_view(),
        name="instructor-commitments",
    ),
    path(
        "classroom-bookings/<int:booking_id>/assign/",
        ClassroomAssignmentView.as_view(),
        name="classroom-assignment",
    ),
    path(
        "classroom-assignments/<int:assignment_id>/",
        ClassroomAssignmentDetailView.as_view(),
        name="classroom-assignment-detail",
    ),
    path("unified-calendar/", UnifiedCalendarView.as_view(), name="unified-calendar"),
    path("coverage-gaps/", CoverageGapView.as_view(), name="coverage-gaps"),
]
