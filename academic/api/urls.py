"""
API URL routing for Academic module (TG-2.1, TG-2.2, TG-2.3, TG-2.4, TG-2.5).

All endpoints are tenant-scoped — they mount under `api/` in tenant_urls.py
and are only accessible within a tenant schema context.
"""
from django.urls import include, path
from rest_framework.routers import DefaultRouter

from .accessibility_views import AccessibilityCheckView, AlternativeFormatsView
from .achievement_views import AchievementViewSet
from .activity_type_views import (
    AssignmentExtensionViewSet,
    AssignmentFileDownloadView,
    AssignmentGradeViewSet,
    AssignmentSubmissionViewSet,
    AssignmentViewSet,
    LessonAnswerViewSet,
    LessonAttemptViewSet,
    LessonOverrideViewSet,
    LessonPageViewSet,
    LessonViewSet,
)
from .activity_analytics_views import (
    AssessmentStudentActivityView,
    CourseReportRunView,
    CourseReportsCatalogueView,
    RetentionAlertActionView,
    RetentionView,
    StudentActivityView,
)
from .analytics_views import AdvancedAnalyticsView, CourseAnalyticsView
from .choice_views import ChoiceOptionViewSet, ChoiceViewSet
from .feedback_views import (
    FeedbackOptionViewSet,
    FeedbackQuestionViewSet,
    FeedbackViewSet,
)
from .announcement_views import AnnouncementViewSet
from .attendance_report_views import (
    AttendanceOfferingReportView,
    AttendanceStudentReportView,
    AttendanceStudentSummaryView,
    RegulatoryAttendanceReportView,
)
from .attendance_views import AttendanceMeetingViewSet, AttendanceSettingsView
from .batch_edit_views import BatchEditView
from .bulk_import_views import BulkImportViewSet
from .calculation_views import CalculationColumnViewSet, CourseActivityViewSet
from .calendar_views import (
    CalendarEventViewSet,
    OfferingCalendarFeedView,
    OfferingCalendarView,
)
from .chat_views import ChatChannelViewSet, ChatMessageViewSet
from .content_delivery_views import (
    AvailabilityRuleViewSet,
    ContentProgressViewSet,
    ProgressReportViewSet,
)
from .course_copy_views import ContentCopyViewSet, CourseCopyViewSet
from .public_catalog_views import PublicCatalogDetailView, PublicCatalogView
from .document_views import (
    ContentCollectionViewSet,
    DocumentViewSet,
    KnowledgeCheckViewSet,
    LearningObjectViewSet,
)
from .content_type_views import (
    BookChapterViewSet,
    CourseBookViewSet,
    CourseFolderViewSet,
    CourseLabelViewSet,
    CoursePageViewSet,
    FolderFileViewSet,
)
from .course_delivery_views import (
    ActivityCompletionRuleViewSet,
    ActivityViewSet,
    AvailabilityNodeViewSet,
    CourseCompletionCriteriaViewSet,
    CourseCompletionReportView,
    CourseCompletionSettingsViewSet,
    CourseCompletionView,
    CoursePageView,
    CourseSectionViewSet,
)
from .course_export_views import CourseExportView
from .course_map_views import CourseMapViewSet
from .dashboard_views import DashboardViewSet
from .external_content_views import (
    CloudAttachView,
    CloudProvidersView,
    MashupEmbedView,
    OEmbedPreviewView,
    YouTubeSearchView,
)
from .education_record_views import (
    EducationRecordBatchPdfView,
    EducationRecordSelfView,
    EducationRecordStaffView,
)
from .goals_views import (
    GoalAlignmentViewSet,
    GoalReportViewSet,
    GoalSetViewSet,
)
from .gradebook_phase4_views import (
    GradeCategoryViewSet,
    GradeHistoryViewSet,
    GradebookReportView,
    GradebookSettingsViewSet,
)
from .group_views import GroupSetViewSet
from .teaching_views import TeachingAssignmentViewSet
from .views import (
    AcademicSessionViewSet,
    AddDropRequestViewSet,
    AssessmentComponentViewSet,
    ContentBlockViewSet,
    ContentItemViewSet,
    ContentSearchView,
    CourseMapView,
    CourseModuleViewSet,
    CourseOfferingViewSet,
    CourseVersionViewSet,
    CourseViewSet,
    DepartmentViewSet,
    EnrollmentViewSet,
    GradePointViewSet,
    GradeRecordViewSet,
    GradingScaleViewSet,
    InstitutionViewSet,
    ProgramViewSet,
    ScoreEntryViewSet,
    StudentDashboardViewSet,
    TermViewSet,
)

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
router.register(r"blocks", ContentBlockViewSet, basename="block")
# P2: Ultra Documents / Knowledge Checks (C1/C2/C14), LOR (B14), Collection (B13)
router.register(r"documents", DocumentViewSet, basename="document")
router.register(r"knowledge-checks", KnowledgeCheckViewSet, basename="knowledge-check")
router.register(r"learning-objects", LearningObjectViewSet, basename="learning-object")
router.register(r"content-collection", ContentCollectionViewSet, basename="content-collection")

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
# Phase 4 gradebook: categories, settings, history.
router.register(r"grade-categories", GradeCategoryViewSet, basename="grade-category")
router.register(
    r"gradebook-settings", GradebookSettingsViewSet,
    basename="gradebook-settings",
)
router.register(r"grade-history", GradeHistoryViewSet, basename="grade-history")
router.register(r"student", StudentDashboardViewSet, basename="student")

# Bulk import
router.register(r"bulk-import", BulkImportViewSet, basename="bulk-import")

# Announcements
router.register(r"announcements", AnnouncementViewSet, basename="announcement")

# Calendar
router.register(r"calendar-events", CalendarEventViewSet, basename="calendar-event")
router.register(r"achievements", AchievementViewSet, basename="achievement")

# Course group chat
chat_router = DefaultRouter()
chat_router.register(r"chat/channels", ChatChannelViewSet, basename="chat-channel")
chat_router.register(r"chat/messages", ChatMessageViewSet, basename="chat-message")

# Course copy
router.register(r"course-copy", CourseCopyViewSet, basename="course-copy")
# Copy Content between courses (P3 B2)
router.register(r"content-copy", ContentCopyViewSet, basename="content-copy")

# Goals / outcomes alignment (Blackboard parity — T-BB-03)
router.register(r"goal-sets", GoalSetViewSet, basename="goal-set")
router.register(r"goal-alignments", GoalAlignmentViewSet, basename="goal-alignment")
router.register(r"goals", GoalReportViewSet, basename="goal")

# Course-level teaching roles
router.register(r"teaching-assignments", TeachingAssignmentViewSet, basename="teaching-assignment")

# Content delivery (conditional availability & progress tracking)
router.register(r"content-progress", ContentProgressViewSet, basename="content-progress")
router.register(r"progress-reports", ProgressReportViewSet, basename="progress-report")
router.register(r"availability-rules", AvailabilityRuleViewSet, basename="availability-rule")

# Phase 0 course delivery (Moodle spec): sections, unified activities,
# availability trees, completion rules/criteria/settings.
# Canonical path is course-sections/: plain "sections" collided with the
# assessment app's AssessmentSectionViewSet (both mounted at the API root;
# academic is included first, so it shadowed assessment list/detail/CRUD).
# "sections" stays as a deprecated alias for course sections — that is the
# resource the old path actually served (and published in the v1 schema),
# so existing clients keep working; new clients use course-sections/.
router.register(r"course-sections", CourseSectionViewSet, basename="course-section")
router.register(r"sections", CourseSectionViewSet, basename="section")
router.register(r"activities", ActivityViewSet, basename="activity")
router.register(r"availability-nodes", AvailabilityNodeViewSet, basename="availability-node")
router.register(
    r"activity-completion-rules", ActivityCompletionRuleViewSet,
    basename="activity-completion-rule",
)
router.register(
    r"course-completion-settings", CourseCompletionSettingsViewSet,
    basename="course-completion-settings",
)
router.register(
    r"course-completion-criteria", CourseCompletionCriteriaViewSet,
    basename="course-completion-criteria",
)

# Phase 4 content resources: page, label, folder, book.
router.register(r"course-pages", CoursePageViewSet, basename="course-page-resource")
router.register(r"course-labels", CourseLabelViewSet, basename="course-label")
router.register(r"course-folders", CourseFolderViewSet, basename="course-folder")
router.register(r"folder-files", FolderFileViewSet, basename="folder-file")
router.register(r"course-books", CourseBookViewSet, basename="course-book")
router.register(r"book-chapters", BookChapterViewSet, basename="book-chapter")

# Phase 3 activities (Moodle spec): Assignment and Lesson.
router.register(r"assignments", AssignmentViewSet, basename="assignment")
router.register(
    r"assignment-submissions", AssignmentSubmissionViewSet,
    basename="assignment-submission",
)
router.register(
    r"assignment-grades", AssignmentGradeViewSet,
    basename="assignment-grade",
)
router.register(
    r"assignment-extensions", AssignmentExtensionViewSet,
    basename="assignment-extension",
)
router.register(r"lessons", LessonViewSet, basename="lesson")
router.register(r"lesson-pages", LessonPageViewSet, basename="lesson-page")
router.register(r"lesson-answers", LessonAnswerViewSet, basename="lesson-answer")
router.register(r"lesson-attempts", LessonAttemptViewSet, basename="lesson-attempt")
router.register(
    r"lesson-overrides", LessonOverrideViewSet, basename="lesson-override",
)

# Phase 5 activities: Choice and Feedback.
router.register(r"choices", ChoiceViewSet, basename="choice")
router.register(r"choice-options", ChoiceOptionViewSet, basename="choice-option")
router.register(r"feedbacks", FeedbackViewSet, basename="feedback")
router.register(
    r"feedback-questions", FeedbackQuestionViewSet, basename="feedback-question",
)
router.register(r"feedback-options", FeedbackOptionViewSet, basename="feedback-option")

# Role-aware dashboard
dashboard_router = DefaultRouter()
dashboard_router.register(r"dashboard", DashboardViewSet, basename="dashboard")

urlpatterns = [
    # Cloud-storage picker (C4) + mashups (C10) — P2.
    path("cloud-storage/providers/", CloudProvidersView.as_view(),
         name="cloud-storage-providers"),
    path("cloud-storage/attach/", CloudAttachView.as_view(),
         name="cloud-storage-attach"),
    path("mashups/youtube/search/", YouTubeSearchView.as_view(),
         name="mashup-youtube-search"),
    path("mashups/oembed/", OEmbedPreviewView.as_view(),
         name="mashup-oembed"),
    path("mashups/embed/", MashupEmbedView.as_view(),
         name="mashup-embed"),
    path("content/search/", ContentSearchView.as_view(), name="content-search"),
    path("course-map/", CourseMapView.as_view(), name="course-map"),
    path(
        "course-map/admin/",
        CourseMapViewSet.as_view({"get": "admin_dashboard_map"}),
        name="course-map-admin",
    ),
    # Assignment file download (submission files and feedback files).
    path(
        "assignment-files/<int:pk>/download/",
        AssignmentFileDownloadView.as_view(),
        name="assignment-file-download",
    ),
    # Batch edit of content items (Blackboard parity — T-BB-01)
    path("batch-edit/", BatchEditView.as_view(), name="batch-edit"),
    path(
        "offerings/<int:offering_id>/course-page/",
        CoursePageView.as_view(),
        name="course-page",
    ),
    path(
        "courses/<int:course_id>/completion/me/",
        CourseCompletionView.as_view(),
        name="course-completion-me",
    ),
    path(
        "courses/<int:course_id>/completion/report/",
        CourseCompletionReportView.as_view(),
        name="course-completion-report",
    ),
    path(
        "offerings/<int:offering_id>/gradebook/report/",
        GradebookReportView.as_view(),
        name="gradebook-report",
    ),
    # Course content/archive export (T-BB-12). Explicit path: the router's
    # detail route is /courses/{pk}/ and would never reach /export/.
    path(
        "courses/<int:course_id>/export/",
        CourseExportView.as_view(),
        name="course-export",
    ),
    # The course's own calendar (CourseCalendarTab). An explicit path, not a
    # viewset action: it reads the same aggregate adapters the personal
    # calendar does, so a client's `?sources=` and `?from=&to=` mean the same
    # thing on both. See OfferingCalendarView's docstring.
    path(
        "offerings/<int:offering_id>/calendar/",
        OfferingCalendarView.as_view(),
        name="offering-calendar",
    ),
    # The same rows as .ics, for an external calendar app. A plain Django view:
    # the body is not JSON and the credential is a token, not a session.
    path(
        "offerings/<int:offering_id>/calendar.ics",
        OfferingCalendarFeedView.as_view(),
        name="offering-calendar-feed",
    ),
    path("", include(router.urls)),
    path("", include(dashboard_router.urls)),
    path("", include(chat_router.urls)),
]

# Accessibility (Ally parity #23) — explicit paths, not a router prefix,
# so the URLs read /api/content/accessibility-check/ and
# /api/content/{id}/alternative-formats/
urlpatterns += [
    path(
        "content/accessibility-check/",
        AccessibilityCheckView.as_view(),
        name="accessibility-check",
    ),
    path(
        "content/<int:pk>/alternative-formats/",
        AlternativeFormatsView.as_view(),
        name="content-alternative-formats",
    ),
]

# Education-record export (FERPA/GDPR §5.1) — explicit paths:
# /api/student/education-record/ (self) and
# /api/students/{id}/education-record/ (school officials)
urlpatterns += [
    path(
        "student/education-record/",
        EducationRecordSelfView.as_view(),
        name="education-record",
    ),
    path(
        "students/<int:student_id>/education-record/",
        EducationRecordStaffView.as_view(),
        name="student-education-record",
    ),
    # Async batch PDF pipeline (suggested-feature 3.1)
    path(
        "students/education-record/batch-pdf/",
        EducationRecordBatchPdfView.as_view(),
        name="education-record-batch-pdf",
    ),
]

# Per-course attendance print/export (Unified Upgrade §5.1 / §5.2).
# Read (?format=json) draws the FERPA read budget; pdf/csv draw the
# export budget. Every generation is audited.
urlpatterns += [
    path(
        "offerings/<int:offering_id>/analytics/",
        CourseAnalyticsView.as_view(),
        name="offering-analytics",
    ),
    # P2 item 9 — activity instrumentation surfaces (instructor-only).
    path(
        "analytics/",
        AdvancedAnalyticsView.as_view(),
        name="advanced-analytics",
    ),
    path(
        "offerings/<int:offering_id>/analytics/students/",
        StudentActivityView.as_view(),
        name="offering-student-activity",
    ),
    path(
        "assessments/<int:assessment_id>/student-activity/",
        AssessmentStudentActivityView.as_view(),
        name="assessment-student-activity",
    ),
    path(
        "offerings/<int:offering_id>/analytics/retention/",
        RetentionView.as_view(),
        name="offering-retention",
    ),
    path(
        "offerings/<int:offering_id>/analytics/retention/alerts/<int:alert_id>/",
        RetentionAlertActionView.as_view(),
        name="offering-retention-alert-action",
    ),
    path(
        "offerings/<int:offering_id>/analytics/reports/",
        CourseReportsCatalogueView.as_view(),
        name="offering-course-reports",
    ),
    path(
        "offerings/<int:offering_id>/analytics/reports/<slug:slug>/",
        CourseReportRunView.as_view(),
        name="offering-course-report-run",
    ),
    path(
        "courses/<int:offering_id>/attendance/settings/",
        AttendanceSettingsView.as_view(),
        name="attendance-settings",
    ),
    path(
        "courses/<int:offering_id>/attendance/print/",
        AttendanceOfferingReportView.as_view(),
        name="attendance-offering-print",
    ),
    path(
        "students/<int:student_id>/attendance/",
        AttendanceStudentReportView.as_view(),
        name="student-attendance",
    ),
    path(
        "students/<int:student_id>/attendance/summary/",
        AttendanceStudentSummaryView.as_view(),
        name="student-attendance-summary",
    ),
    # Mapping §15.3 row #19 — the hours return an aviation authority
    # reads (flight / simulator / ground hours per candidate).
    path(
        "courses/<int:offering_id>/attendance/regulatory/",
        RegulatoryAttendanceReportView.as_view(),
        name="attendance-regulatory",
    ),
]


# Public guest catalogue (P3 A9) — anonymous, published courses only.
urlpatterns += [
    path("public-catalog/", PublicCatalogView.as_view(), name="public-catalog"),
    path(
        "public-catalog/<int:course_id>/",
        PublicCatalogDetailView.as_view(),
        name="public-catalog-detail",
    ),
]
