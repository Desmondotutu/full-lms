from django_tenants.models import TenantMixin, DomainMixin
from django.db import models
from django.utils import timezone
from colorfield.fields import ColorField
import uuid
import logging

logger = logging.getLogger(__name__)

class Tenant(TenantMixin):
    # Organization details
    subdomain = models.CharField(max_length=63, unique=True)
    organization_name = models.CharField(max_length=255)
    account_number = models.CharField(max_length=20, unique=True, null=True, blank=True, editable=False)

    # Contact information
    organization_email = models.EmailField(null=True, blank=True)
    first_name = models.CharField(max_length=150, blank=True)
    last_name = models.CharField(max_length=150, blank=True)
    phone_number = models.CharField(max_length=15, unique=True, null=True, blank=True)
    billing_address = models.TextField(null=True, blank=True)

    # Branding
    logo = models.ImageField(upload_to='tenant_logos/', null=True, blank=True)
    brand_color = ColorField(max_length=27, default='#000000', format="hexa", null=True, blank=True)

    # Edition & Entitlements (AviatoLMS-specific)
    EDITION_CHOICES = [
        ('starter', 'Starter'),
        ('professional', 'Professional'),
        ('institutional', 'Institutional'),
        ('enterprise', 'Enterprise'),
    ]
    edition = models.CharField(max_length=20, choices=EDITION_CHOICES, default='starter')

    # Feature flags — admin-controlled toggles at the tenant level
    allow_instructor_course_creation = models.BooleanField(
        default=False,
        help_text="If enabled, instructors can create and manage their own courses.",
    )

    # Data retention (GDPR/FERPA) — applied by apply_data_retention
    data_retention_years = models.PositiveIntegerField(
        default=5,
        help_text="Academic records are retained this many years after the "
                  "user was last active before being flagged for anonymization.",
    )
    data_retention_enabled = models.BooleanField(
        default=False,
        help_text="When enabled, the apply_data_retention command anonymizes "
                  "inactive users past the retention window.",
    )

    # Localization: default UI/email language for users without a preference
    default_language = models.CharField(max_length=10, default='en')

    # Status tracking
    STATUS_CHOICES = [
        ('pending', 'Pending Setup'),
        ('creating', 'Creating Schema'),
        ('provisioning', 'Setting Up'),
        ('active', 'Active'),
        ('failed', 'Setup Failed'),
    ]

    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='pending')
    is_active = models.BooleanField(default=True)
    onboarding_completed_at = models.DateTimeField(null=True, blank=True)

    # CRITICAL: Disable automatic schema creation to prevent timeouts
    auto_create_schema = False

    def save(self, *args, **kwargs):
        """Generate account number for new tenants."""
        if not self.account_number:
            self.account_number = f"AC-{uuid.uuid4().hex[:8].upper()}"

        # Set schema_name from subdomain
        if not self.schema_name:
            self.schema_name = self.subdomain

        super().save(*args, **kwargs)

    def __str__(self):
        return self.organization_name


class Domain(DomainMixin):
    pass
