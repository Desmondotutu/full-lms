from django.contrib.auth.models import AbstractBaseUser, BaseUserManager, PermissionsMixin
from django.db import models
from django.utils import timezone

# Canonical role/permission definitions live in core_platform.rbac, which
# never imports from accounts at module load — so this dependency stays
# one-directional.
from core_platform.rbac import RETIRED_ROLE_MAP as _RETIRED_ROLE_MAP

class CustomUserManager(BaseUserManager):
    def create_user(self, email, password=None, **extra_fields):
        if not email:
            raise ValueError("Email is required")
        email = self.normalize_email(email)
        user = self.model(email=email, **extra_fields)
        user.set_password(password)
        user.save(using=self._db)
        return user

    def create_super_admin(self, email, password=None, **extra_fields):
        """Creates a global super admin in the public schema."""
        extra_fields.setdefault('is_staff', True)
        extra_fields.setdefault('is_superuser', True)
        extra_fields.setdefault('is_active', True)
        extra_fields.setdefault('role', 'platform_admin')
        extra_fields.setdefault('is_global_user', True)

        required_fields = ['first_name', 'last_name', 'phone_number', 'staff_id']
        for field in required_fields:
            if not extra_fields.get(field):
                raise ValueError(f"Super admin must have {field} set.")

        return self.create_user(email, password, **extra_fields)

    def create_institution_admin(self, email, password=None, **extra_fields):
        """Creates an institution-level admin (non-superuser, institution-scoped).

        Formerly ``create_tenant_admin`` — the role slug was renamed from
        ``tenant_admin`` to ``institution_admin`` as part of the single-app
        naming cleanup; this method is the named creator for that role.
        """
        extra_fields.setdefault('is_staff', True)
        extra_fields.setdefault('is_superuser', False)
        extra_fields.setdefault('is_active', True)
        extra_fields.setdefault('role', 'institution_admin')
        extra_fields.setdefault('is_global_user', False)

        required_fields = ['first_name', 'last_name', 'phone_number', 'staff_id']
        for field in required_fields:
            if not extra_fields.get(field):
                raise ValueError(f"Institution admin must have {field} set.")

        return self.create_user(email, password, **extra_fields)


class CustomUser(AbstractBaseUser, PermissionsMixin):
    """A platform account.

    ``role`` is the *primary* system role — institution-wide scope, and
    what the UI labels and ``Login As`` report. Course-level roles
    (Teaching Assistant, Grader, Course Builder, Facilitator, Live
    Session Host) are **not** here: they belong to one offering and live
    on ``academic.TeachingAssignment``, per
    docs/role_extract_for_reference.txt Part I §1.2 ("A Student
    institution role is not the same as a Student course role").

    ``roles`` holds additional system roles; permissions are the union
    across all of them (the Union Rule, Part I §1.1).

    The former ``tenant_admin`` role slug was renamed to ``institution_admin``
    during the single-app naming cleanup; ``CustomUserManager`` exposes the
    named creator as ``create_institution_admin``.
    """

    ROLE_CHOICES = (
        # System administration
        ('platform_admin', 'System Administrator'),
        ('institution_admin', 'Institution Administrator'),
        # Tier 2 — institutional functions
        ('compliance_officer', 'Compliance Officer'),
        ('ai_administrator', 'AI Administrator'),
        ('transcript_officer', 'Transcript Officer'),
        # Tier 3 — operational administration
        ('training_coordinator', 'Training Coordinator'),
        ('course_admin', 'Course Admin'),
        ('user_admin', 'User Admin'),
        # Tier 4 — teaching and assessment
        ('chief_flight_instructor', 'Chief Flight Instructor'),
        ('examiner', 'Examiner'),
        ('instructor', 'Instructor'),
        # TOE accountable posts (P3 D1) — seeded by migration 0022 /
        # `seed_toe_roles`; permissions in core_platform.rbac.
        ('accountable_manager', 'Accountable Manager'),
        ('head_of_training', 'Head of Training'),
        ('quality_manager', 'Quality Manager'),
        ('examination_manager', 'Examination Manager'),
        ('chief_instructor', 'Chief Instructor'),
        ('assessor', 'Assessor'),
        ('invigilator', 'Invigilator'),
        ('auditor', 'Auditor'),
        # Tier 5 — learning (the TOE "Learner"; slug stays `student`)
        ('student', 'Learner (Student)'),
        # Floor — read-only (also the observer replacement)
        ('guest', 'Guest'),
    )
    # Retired role slugs → the role that absorbed them. Defined once in
    # core_platform.rbac (the canonical role/permission module) and
    # aliased here so callers can read it off the model.
    RETIRED_ROLE_MAP = _RETIRED_ROLE_MAP

    staff_id = models.CharField(max_length=50, unique=True, null=True, blank=True)
    email = models.EmailField(unique=True, null=True, blank=True)
    first_name = models.CharField(max_length=150, blank=True)
    middle_name = models.CharField(max_length=150, blank=True)
    last_name = models.CharField(max_length=150, blank=True)
    phone_number = models.CharField(max_length=15, unique=True, null=True, blank=True)
    # max_length 32: fits every ROLE_CHOICES value (longest:
    # 'chief_flight_instructor', 23 chars) and every retired slug.
    role = models.CharField(max_length=32, choices=ROLE_CHOICES, default='student')
    # Union Rule: extra system roles beyond the primary one. Empty for
    # every pre-existing user, so behaviour is unchanged unless rows are
    # added. Kept separate from ``custom_role_assignments`` (tenant-
    # defined roles whose permissions are stored in the DB).
    roles = models.ManyToManyField(
        'accounts.Role',
        blank=True,
        related_name='holders',
        help_text=(
            "Additional system roles. Permissions are the union of the "
            "primary role and these; the primary role stays authoritative "
            "for display and for code that reads ``role`` directly."
        ),
    )
    is_active = models.BooleanField(default=True)
    legal_hold = models.BooleanField(
        default=False,
        help_text=(
            "Legal/regulatory hold: blocks GDPR erasure for this subject while "
            "records must be retained (FERPA compliance exception)."
        ),
    )
    is_staff = models.BooleanField(default=False)
    is_global_user = models.BooleanField(default=False)
    is_email_verified = models.BooleanField(default=False)
    is_phone_verified = models.BooleanField(default=False)
    preferred_language = models.CharField(
        max_length=10, default='', blank=True,
        help_text="UI + email language (ISO 639-1). Empty = tenant default.",
    )
    notification_preferences = models.JSONField(
        default=dict, blank=True,
        help_text=(
            "Per-event notification routing. Keys are event slugs "
            "(grade_posted, announcement, …); values are "
            "{in_app: bool, email: bool, digest: bool}."
        ),
    )
    date_joined = models.DateTimeField(default=timezone.now)
    last_login = models.DateTimeField(blank=True, null=True)
    pin = models.CharField(max_length=128, blank=True, null=True)

    USERNAME_FIELD = 'email'
    EMAIL_FIELD = 'email'
    REQUIRED_FIELDS = ['first_name','last_name','phone_number', 'staff_id']

    class Meta:
        verbose_name = 'Registered User'
        verbose_name_plural = 'Registered Users'
        ordering = ['-date_joined']

    objects = CustomUserManager()

    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)

    def __str__(self):
        return self.email or self.staff_id or f"{self.first_name} {self.last_name}"

    def get_full_name(self):
        return f"{self.first_name} {self.last_name}".strip()

    def get_short_name(self):
        return self.first_name

    def set_pin(self, raw_pin):
        from django.contrib.auth.hashers import make_password
        self.pin = make_password(raw_pin)

    def check_pin(self, raw_pin):
        from django.contrib.auth.hashers import check_password
        return check_password(raw_pin, self.pin)
