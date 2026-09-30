"""
API URL routing for Academic module (TG-2.1, TG-2.2, TG-2.3, TG-2.4, TG-2.5).

All endpoints are tenant-scoped — they mount under `api/` in tenant_urls.py
and are only accessible within a tenant schema context.
"""
from django.urls import path, include
from rest_framework.routers import DefaultRouter

from .dashboard_views import DashboardViewSet
from .views import (
    CourseViewSet, CourseVersionViewSet, CourseOfferingViewSet,
    CourseModuleViewSet, ContentItemViewSet,
    EnrollmentViewSet, AddDropRequestViewSet,
    AssessmentComponentViewSet, ScoreEntryViewSet, GradeRecordViewSet,
    GradingScaleViewSet, GradePointViewSet,
    StudentDashboardViewSet,
    InstitutionViewSet, DepartmentViewSet, ProgramViewSet,
    AcademicSessionViewSet, TermViewSet,
)
from .bulk_import_views import BulkImportViewSet
from .announcement_views import AnnouncementViewSet
from .calendar_views import CalendarEventViewSet
from .chat_views import ChatChannelViewSet, ChatMessageViewSet
from .course_copy_views import CourseCopyViewSet
from .teaching_views import TeachingAssignmentViewSet
from .content_delivery_views import (
    AvailabilityRuleViewSet, ContentProgressViewSet, ProgressReportViewSet,
)
from .attendance_views import AttendanceMeetingViewSet
from .group_views import GroupSetViewSet
from .calculation_views import CalculationColumnViewSet, CourseActivityViewSet

router = DefaultRouter()

# Reference data
router.register(r"institutions", InstitutionViewSet, basename="institution")
router.register(r"departments", DepartmentViewSet, basename="department")
router.register(r"programs", ProgramViewSet, basename="program")
router.register(r"sessions", AcademicSessionViewSet, basename="session")
router.register(r"terms", TermViewSet, basename="term")

# Course catalog
router.register(r"courses", CourseViewSet, basename="course")
router.register(r"course-versions", CourseVersionViewSet, basename="course-version")
router.register(r"offerings", CourseOfferingViewSet, basename="offering")
router.register(r"modules", CourseModuleViewSet, basename="module")
router.register(r"content-items", ContentItemViewSet, basename="content-item")

# Attendance (Phase B — Blackboard row #66)
router.register(r"attendance-meetings", AttendanceMeetingViewSet, basename="attendance-meeting")

# Course groups (Phase C — Blackboard rows #43–47)
router.register(r"group-sets", GroupSetViewSet, basename="group-set")

# Calculation columns + activity report (Phase D — rows #67, #51)
router.register(r"calculation-columns", CalculationColumnViewSet, basename="calculation-column")
router.register(r"activity-reports", CourseActivityViewSet, basename="activity-report")

# Enrollment
router.register(r"enrollments", EnrollmentViewSet, basename="enrollment")
router.register(r"add-drop-requests", AddDropRequestViewSet, basename="add-drop-request")

# Gradebook
router.register(r"assessment-components", AssessmentComponentViewSet, basename="assessment-component")
router.register(r"score-entries", ScoreEntryViewSet, basename="score-entry")
router.register(r"grade-records", GradeRecordViewSet, basename="grade-record")
router.register(r"grading-scales", GradingScaleViewSet, basename="grading-scale")
router.register(r"grade-points", GradePointViewSet, basename="grade-point")
router.register(r"student", StudentDashboardViewSet, basename="student")

# Bulk import
router.register(r"bulk-import", BulkImportViewSet, basename="bulk-import")

# Announcements
router.register(r"announcements", AnnouncementViewSet, basename="announcement")

# Calendar
router.register(r"calendar-events", CalendarEventViewSet, basename="calendar-event")

# Course group chat
chat_router = DefaultRouter()
chat_router.register(r"chat/channels", ChatChannelViewSet, basename="chat-channel")
chat_router.register(r"chat/messages", ChatMessageViewSet, basename="chat-message")

# Course copy
router.register(r"course-copy", CourseCopyViewSet, basename="course-copy")

# Course-level teaching roles
router.register(r"teaching-assignments", TeachingAssignmentViewSet, basename="teaching-assignment")

# Content delivery (conditional availability & progress tracking)
router.register(r"content-progress", ContentProgressViewSet, basename="content-progress")
router.register(r"progress-reports", ProgressReportViewSet, basename="progress-report")
router.register(r"availability-rules", AvailabilityRuleViewSet, basename="availability-rule")

# Role-aware dashboard
dashboard_router = DefaultRouter()
dashboard_router.register(r"dashboard", DashboardViewSet, basename="dashboard")

urlpatterns = [
    path("", include(router.urls)),
    path("", include(dashboard_router.urls)),
    path("", include(chat_router.urls)),
]
