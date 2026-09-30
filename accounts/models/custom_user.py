from django.contrib.auth.models import AbstractBaseUser, BaseUserManager, PermissionsMixin
from django.db import models
from django.utils import timezone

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

    def create_tenant_admin(self, email, password=None, **extra_fields):
        """Creates a tenant-level admin (non-superuser, tenant-scoped)."""
        extra_fields.setdefault('is_staff', True)
        extra_fields.setdefault('is_superuser', False)
        extra_fields.setdefault('is_active', True)
        extra_fields.setdefault('role', 'tenant_admin')
        extra_fields.setdefault('is_global_user', False)

        required_fields = ['first_name', 'last_name', 'phone_number', 'staff_id']
        for field in required_fields:
            if not extra_fields.get(field):
                raise ValueError(f"Tenant admin must have {field} set.")

        return self.create_user(email, password, **extra_fields)


class CustomUser(AbstractBaseUser, PermissionsMixin):
    ROLE_CHOICES = (
        ('platform_admin', 'Platform Admin'),
        ('tenant_admin', 'Tenant Admin'),
        ('instructor', 'Instructor'),
        ('student', 'Student'),
        ('registrar', 'Registrar'),
        ('observer', 'Observer'),
    )

    staff_id = models.CharField(max_length=50, unique=True, null=True, blank=True)
    email = models.EmailField(unique=True, null=True, blank=True)
    first_name = models.CharField(max_length=150, blank=True)
    middle_name = models.CharField(max_length=150, blank=True)
    last_name = models.CharField(max_length=150, blank=True)
    phone_number = models.CharField(max_length=15, unique=True, null=True, blank=True)
    role = models.CharField(max_length=20, choices=ROLE_CHOICES, default='student')
    is_active = models.BooleanField(default=True)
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
