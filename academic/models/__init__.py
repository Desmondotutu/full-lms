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
from .content_types import (
    BookChapter,
    CourseBook,
    CourseFolder,
    CourseLabel,
    CoursePage,
    FolderFile,
)
from .course import (
    ContentBlock,
    ContentCollectionFile,
    ContentItem,
    KnowledgeCheckAttempt,
    LearningObject,
    Course,
    CourseFavorite,  # noqa: F401 - re-exported for app imports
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
    GradeCategory,
    GradeHistory,
    GradeRecord,
    GradebookSettings,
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
from .activity_tracking import (  # noqa: F401 - re-exported for app imports
    CourseAccessRecord,
    RetentionAlert,
    RetentionSettings,
    UserActivity,
)

__all__ = [
    # Institution
    "Institution", "Department", "Program",
    "AcademicSession", "Term",
    "GradingScale", "GradePoint",
    # Courses
    "Course", "CourseOffering",
    "CourseModule", "ContentItem", "ContentBlock",
    "KnowledgeCheckAttempt", "LearningObject", "ContentCollectionFile",
    "CourseVersion",
    # Enrollment
    "Enrollment", "EnrollmentAudit",
    "AddDropRequest", "EnrollmentRules",
    # Gradebook
    "AssessmentComponent", "ScoreEntry",
    "GradeCalculator", "GradeRecord",
    "GradeCategory", "GradebookSettings", "GradeHistory",
    # Announcements
    "Announcement",
    # Calendar
    "CalendarEvent",
    # Phase 4 content resources
    "CoursePage", "CourseLabel", "CourseFolder", "FolderFile",
    "CourseBook", "BookChapter",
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

from .activity_types import (
    Assignment,
    AssignmentExtension,
    AssignmentFile,
    AssignmentGrade,
    AssignmentSubmission,
    AssignmentSubmissionMember,
    Choice,
    ChoiceAnswer,
    ChoiceOption,
    Feedback,
    FeedbackAnswer,
    FeedbackOption,
    FeedbackQuestion,
    FeedbackResponse,
    Lesson,
    LessonAnswer,
    LessonAttempt,
    LessonAttemptAnswer,
    LessonGrade,
    LessonOverride,
    LessonPage,
    LessonTimer,
)
from .course_delivery import (
    Activity,
    ActivityCompletion,
    ActivityCompletionRule,
    AvailabilityNode,
    CourseCompletion,
    CourseCompletionCriteria,
    CourseCompletionSettings,
    CourseSection,
)

__all__ += [
    "CourseSection", "Activity", "AvailabilityNode",
    "ActivityCompletionRule", "ActivityCompletion",
    "CourseCompletionSettings", "CourseCompletionCriteria", "CourseCompletion",
    # Phase 3 activities
    "Assignment", "AssignmentSubmission", "AssignmentSubmissionMember",
    "AssignmentGrade", "AssignmentExtension", "AssignmentFile",
    "Lesson", "LessonPage", "LessonAnswer", "LessonAttempt", "LessonTimer",
    "LessonAttemptAnswer", "LessonGrade", "LessonOverride",
    # Phase 5 activities
    "Choice", "ChoiceOption", "ChoiceAnswer",
    "Feedback", "FeedbackQuestion", "FeedbackOption",
    "FeedbackResponse", "FeedbackAnswer",
]
