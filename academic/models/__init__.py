from .institution import (
    Institution, Department, Program,
    AcademicSession, Term,
    GradingScale, GradePoint,
)
from .course import (
    Course, CourseOffering,
    CourseModule, ContentItem,
    CourseFavorite,
    CourseVersion,
)
from .enrollment import (
    Enrollment, EnrollmentAudit,
    AddDropRequest, EnrollmentRules,
)
from .gradebook import (
    AssessmentComponent, ScoreEntry,
    GradeCalculator, GradeRecord,
)
from .announcement import Announcement
from .calendar import CalendarEvent
from .chat import ChatChannel, ChatChannelMember, ChatMessage
from .teaching import TeachingAssignment
from .content_delivery import (
    ContentAvailabilityRule, ContentProgress,
    ContentAccessibilityReport,
)
from .attendance import AttendanceMeeting, AttendanceRecord
from .course_groups import GroupSet, CourseGroup, GroupMembership
from .calculation import CalculationColumn
from .integrations import (
    CalendarFeedToken, OriginalityReport, SCORMAttempt, SCORMPackage,
)

__all__ = [
    # Institution
    "Institution", "Department", "Program",
    "AcademicSession", "Term",
    "GradingScale", "GradePoint",
    # Courses
    "Course", "CourseOffering",
    "CourseModule", "ContentItem",
    "CourseVersion",
    # Enrollment
    "Enrollment", "EnrollmentAudit",
    "AddDropRequest", "EnrollmentRules",
    # Gradebook
    "AssessmentComponent", "ScoreEntry",
    "GradeCalculator", "GradeRecord",
    # Announcements
    "Announcement",
    # Calendar
    "CalendarEvent",
    # Course group chat
    "ChatChannel", "ChatChannelMember", "ChatMessage",
    # Course-level teaching roles
    "TeachingAssignment",
    # Content delivery (conditional availability & progress)
    "ContentAvailabilityRule", "ContentProgress",
    # Accessibility (WCAG 2.2 AA / Ally parity)
    "ContentAccessibilityReport",
    # Attendance
    "AttendanceMeeting", "AttendanceRecord",
    # Course groups (Phase C)
    "GroupSet", "CourseGroup", "GroupMembership",
    # Calculation columns (Phase D)
    "CalculationColumn",
    # Integrations (Phase E)
    "CalendarFeedToken", "OriginalityReport", "SCORMAttempt", "SCORMPackage",
]
