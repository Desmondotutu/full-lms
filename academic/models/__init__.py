from .institution import (
    Institution, Department, Program,
    AcademicSession, Term,
    GradingScale, GradePoint,
)
from .course import (
    Course, CourseOffering,
    CourseModule, ContentItem, ContentBlock,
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
from .attendance import AttendanceMeeting, AttendancePolicy, AttendanceRecord
from .course_groups import GroupSet, CourseGroup, GroupMembership
from .calculation import CalculationColumn
from .achievements import Achievement, AchievementAward
from .goals import GoalSet, Goal, ContentGoalAlignment, AssessmentGoalAlignment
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
    "CourseModule", "ContentItem", "ContentBlock",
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
    "AttendanceMeeting", "AttendanceRecord", "AttendancePolicy",
    # Goals / outcomes alignment
    "GoalSet", "Goal", "ContentGoalAlignment", "AssessmentGoalAlignment",
    # Course groups (Phase C)
    "GroupSet", "CourseGroup", "GroupMembership",
    # Calculation columns (Phase D)
    "CalculationColumn",
    # Course achievements (gamification)
    "Achievement", "AchievementAward",
    # Integrations (Phase E)
    "CalendarFeedToken", "OriginalityReport", "SCORMAttempt", "SCORMPackage",
]
