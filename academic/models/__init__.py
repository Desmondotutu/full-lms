from .achievements import Achievement, AchievementAward
from .announcement import Announcement
from .attendance import AttendanceMeeting, AttendancePolicy, AttendanceRecord
from .calculation import CalculationColumn
from .calendar import CalendarEvent
from .chat import ChatChannel, ChatChannelMember, ChatMessage
from .content_delivery import (
    ContentAccessibilityReport,
    ContentAvailabilityRule,
    ContentProgress,
)
from .course import (
    ContentBlock,
    ContentItem,
    Course,
    CourseFavorite,
    CourseModule,
    CourseOffering,
    CourseVersion,
)
from .course_groups import CourseGroup, GroupMembership, GroupSet
from .enrollment import (
    AddDropRequest,
    Enrollment,
    EnrollmentAudit,
    EnrollmentRules,
)
from .goals import AssessmentGoalAlignment, ContentGoalAlignment, Goal, GoalSet
from .gradebook import (
    AssessmentComponent,
    GradeCalculator,
    GradeRecord,
    ScoreEntry,
)
from .institution import (
    AcademicSession,
    Department,
    GradePoint,
    GradingScale,
    Institution,
    Program,
    Term,
)
from .integrations import (
    CalendarFeedToken,
    OriginalityReport,
    SCORMAttempt,
    SCORMPackage,
)
from .teaching import TeachingAssignment

__all__ = [
    # Institution
    "Institution",
    "Department",
    "Program",
    "AcademicSession",
    "Term",
    "GradingScale",
    "GradePoint",
    # Courses
    "Course",
    "CourseFavorite",
    "CourseOffering",
    "CourseModule",
    "ContentItem",
    "ContentBlock",
    "CourseVersion",
    # Enrollment
    "Enrollment",
    "EnrollmentAudit",
    "AddDropRequest",
    "EnrollmentRules",
    # Gradebook
    "AssessmentComponent",
    "ScoreEntry",
    "GradeCalculator",
    "GradeRecord",
    # Announcements
    "Announcement",
    # Calendar
    "CalendarEvent",
    # Course group chat
    "ChatChannel",
    "ChatChannelMember",
    "ChatMessage",
    # Course-level teaching roles
    "TeachingAssignment",
    # Content delivery (conditional availability & progress)
    "ContentAvailabilityRule",
    "ContentProgress",
    # Accessibility (WCAG 2.2 AA / Ally parity)
    "ContentAccessibilityReport",
    # Attendance
    "AttendanceMeeting",
    "AttendanceRecord",
    "AttendancePolicy",
    # Goals / outcomes alignment
    "GoalSet",
    "Goal",
    "ContentGoalAlignment",
    "AssessmentGoalAlignment",
    # Course groups (Phase C)
    "GroupSet",
    "CourseGroup",
    "GroupMembership",
    # Calculation columns (Phase D)
    "CalculationColumn",
    # Course achievements (gamification)
    "Achievement",
    "AchievementAward",
    # Integrations (Phase E)
    "CalendarFeedToken",
    "OriginalityReport",
    "SCORMAttempt",
    "SCORMPackage",
]
