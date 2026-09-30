from .institution import (
    Institution, Department, Program,
    AcademicSession, Term,
    GradingScale, GradePoint,
)
from .course import (
    Course, CourseOffering,
    CourseModule, ContentItem,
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
from .content_delivery import ContentAvailabilityRule, ContentProgress
from .attendance import AttendanceMeeting, AttendanceRecord
from .course_groups import GroupSet, CourseGroup, GroupMembership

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
    # Attendance
    "AttendanceMeeting", "AttendanceRecord",
    # Course groups (Phase C)
    "GroupSet", "CourseGroup", "GroupMembership",
]
