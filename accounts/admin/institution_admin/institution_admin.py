from django.contrib import admin
from django.contrib.admin import AdminSite
from django.contrib.auth.admin import UserAdmin

from academic.models import (
    AcademicSession,
    AddDropRequest,
    AssessmentComponent,
    ContentItem,
    Course,
    CourseModule,
    CourseOffering,
    CourseVersion,
    Department,
    Enrollment,
    EnrollmentAudit,
    GradePoint,
    GradeRecord,
    GradingScale,
    Institution,
    Program,
    ScoreEntry,
    Term,
)
from accounts.models.custom_user import CustomUser


class InstitutionAdminUserAdmin(UserAdmin):
    """Admin interface for institution-scoped users"""

    list_display = ("staff_id", "email", "first_name", "last_name", "role", "is_staff", "is_active")
    list_filter = ("is_staff", "is_active", "role")
    fieldsets = (
        (None, {"fields": ("staff_id", "password")}),
        ("Personal Info", {"fields": ("email", "first_name", "last_name", "phone_number")}),
        (
            "Permissions",
            {
                "fields": (
                    "role",
                    "is_active",
                    "is_staff",
                    "is_superuser",
                    "groups",
                    "user_permissions",
                )
            },
        ),
        ("Verification", {"fields": ("is_email_verified", "is_phone_verified")}),
        ("Important dates", {"fields": ("last_login", "date_joined")}),
    )
    add_fieldsets = (
        (
            None,
            {
                "classes": ("wide",),
                "fields": (
                    "staff_id",
                    "email",
                    "password1",
                    "password2",
                    "first_name",
                    "last_name",
                    "role",
                    "is_staff",
                    "is_active",
                ),
            },
        ),
    )
    search_fields = ("staff_id", "email", "first_name", "last_name")
    ordering = ("staff_id",)


# ---------------------------------------------------------------------------
# Academic model admins — registered on institution admin site
# ---------------------------------------------------------------------------


class InstitutionAdmin(admin.ModelAdmin):
    list_display = ("name", "short_name", "is_active", "created_at")
    search_fields = ("name", "short_name")
    list_filter = ("is_active",)


class DepartmentAdmin(admin.ModelAdmin):
    list_display = ("name", "code", "institution", "created_at")
    search_fields = ("name", "code")
    list_filter = ("institution",)


class ProgramAdmin(admin.ModelAdmin):
    list_display = (
        "name",
        "code",
        "department",
        "program_type",
        "total_credits_required",
        "is_active",
    )
    search_fields = ("name", "code")
    list_filter = ("program_type", "department", "is_active")


class AcademicSessionAdmin(admin.ModelAdmin):
    list_display = ("name", "code", "institution", "start_date", "end_date", "is_current")
    search_fields = ("name", "code")
    list_filter = ("institution", "is_current")


class TermAdmin(admin.ModelAdmin):
    list_display = (
        "name",
        "code",
        "session",
        "term_type",
        "start_date",
        "end_date",
        "registration_open",
    )
    search_fields = ("name", "code")
    list_filter = ("term_type", "session", "registration_open")


class GradingScaleAdmin(admin.ModelAdmin):
    list_display = ("name", "institution", "scale_type", "is_default")
    search_fields = ("name",)
    list_filter = ("scale_type", "is_default", "institution")


class GradePointAdmin(admin.ModelAdmin):
    list_display = (
        "letter_grade",
        "grade_point",
        "min_percentage",
        "max_percentage",
        "grading_scale",
    )
    list_filter = ("grading_scale",)
    ordering = ("grading_scale", "sort_order")


class CourseAdmin(admin.ModelAdmin):
    list_display = ("code", "title", "institution", "department", "credits", "level", "is_active")
    search_fields = ("code", "title")
    list_filter = ("institution", "department", "level", "is_active")


class CourseOfferingAdmin(admin.ModelAdmin):
    list_display = ("id", "course", "term", "section", "instructor", "status", "capacity")
    search_fields = ("course__code", "course__title", "section")
    list_filter = ("status", "term")
    raw_id_fields = ("course", "term", "instructor")


class CourseModuleAdmin(admin.ModelAdmin):
    list_display = ("title", "course", "order", "is_published")
    search_fields = ("title",)
    list_filter = ("course", "is_published")
    ordering = ("course", "order")


class ContentItemAdmin(admin.ModelAdmin):
    list_display = ("title", "module", "content_type", "order", "is_published")
    search_fields = ("title",)
    list_filter = ("content_type", "is_published")
    ordering = ("module", "order")


class CourseVersionAdmin(admin.ModelAdmin):
    list_display = ("course", "version_number", "state", "created_by", "created_at")
    list_filter = ("state", "course")
    ordering = ("-created_at",)


class EnrollmentAdmin(admin.ModelAdmin):
    list_display = ("id", "student", "course_offering", "status", "enrolled_at")
    search_fields = ("student__email", "student__first_name", "student__last_name")
    list_filter = ("status", "enrollment_source")
    raw_id_fields = ("student", "course_offering")


class EnrollmentAuditAdmin(admin.ModelAdmin):
    list_display = ("enrollment", "actor", "action", "prior_status", "new_status", "timestamp")
    list_filter = ("action",)
    ordering = ("-timestamp",)
    raw_id_fields = ("enrollment", "actor")


class AddDropRequestAdmin(admin.ModelAdmin):
    list_display = ("id", "student", "course_offering", "request_type", "status", "created_at")
    search_fields = ("student__email",)
    list_filter = ("request_type", "status")
    raw_id_fields = ("student", "course_offering", "reviewed_by")


class AssessmentComponentAdmin(admin.ModelAdmin):
    list_display = ("name", "course_offering", "max_score", "weight", "order")
    search_fields = ("name",)
    list_filter = ("course_offering",)
    ordering = ("course_offering", "order")


class ScoreEntryAdmin(admin.ModelAdmin):
    list_display = ("student", "component", "earned_score", "status", "is_moderated", "graded_at")
    search_fields = ("student__email", "student__first_name", "student__last_name")
    list_filter = ("status", "is_moderated")
    raw_id_fields = ("student", "component", "graded_by", "moderated_by")


class GradeRecordAdmin(admin.ModelAdmin):
    list_display = (
        "student",
        "course_offering",
        "total_score",
        "letter_grade",
        "state",
        "version",
        "published_at",
    )
    search_fields = ("student__email", "student__first_name", "student__last_name")
    list_filter = ("state", "letter_grade")
    raw_id_fields = ("student", "course_offering", "published_by", "corrected_from")


# ---------------------------------------------------------------------------
# Institution Admin Site
# ---------------------------------------------------------------------------


class InstitutionAdminSite(AdminSite):
    site_header = "AviatoLMS Institution Admin"
    site_title = "AviatoLMS Institution Admin"
    index_title = "Welcome Institution Admin"

    def has_permission(self, request):
        """Only institution staff can access this admin

        Checks the *union* of the user's system roles, not just the
        primary one, so a user whose admin authority comes from an
        additional role is not locked out of the console they need.
        """
        if not (request.user.is_active and request.user.is_staff and not request.user.is_superuser):
            return False
        from core_platform.rbac import effective_system_roles

        # Same three roles as before the realignment: `registrar` is now
        # `transcript_officer`, which effective_system_roles resolves for
        # un-migrated rows. Deliberately NOT widened to the new
        # course_admin/user_admin roles — granting a legacy Django admin
        # console is a separate decision from the role realignment.
        allowed = {"institution_admin", "instructor", "transcript_officer"}
        return bool(allowed & set(effective_system_roles(request.user)))


institution_admin_site = InstitutionAdminSite(name="institution_admin_site")
institution_admin_site.register(CustomUser, InstitutionAdminUserAdmin)

# Academic models
institution_admin_site.register(Institution, InstitutionAdmin)
institution_admin_site.register(Department, DepartmentAdmin)
institution_admin_site.register(Program, ProgramAdmin)
institution_admin_site.register(AcademicSession, AcademicSessionAdmin)
institution_admin_site.register(Term, TermAdmin)
institution_admin_site.register(GradingScale, GradingScaleAdmin)
institution_admin_site.register(GradePoint, GradePointAdmin)
institution_admin_site.register(Course, CourseAdmin)
institution_admin_site.register(CourseOffering, CourseOfferingAdmin)
institution_admin_site.register(CourseModule, CourseModuleAdmin)
institution_admin_site.register(ContentItem, ContentItemAdmin)
institution_admin_site.register(CourseVersion, CourseVersionAdmin)
institution_admin_site.register(Enrollment, EnrollmentAdmin)
institution_admin_site.register(EnrollmentAudit, EnrollmentAuditAdmin)
institution_admin_site.register(AddDropRequest, AddDropRequestAdmin)
institution_admin_site.register(AssessmentComponent, AssessmentComponentAdmin)
institution_admin_site.register(ScoreEntry, ScoreEntryAdmin)
institution_admin_site.register(GradeRecord, GradeRecordAdmin)
