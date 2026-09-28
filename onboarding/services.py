from django.db import transaction
from communications.services.email_service import EmailService
from communications.services.sms_service import SMSService
from tenants.services.admin_service import TenantAdminService
from django.utils import timezone
import logging
from celery import chain
from django.conf import settings

base_domain = settings.BASE_DOMAIN
logger = logging.getLogger(__name__)

class TenantOnboardingService:
    def __init__(self, tenant):
        self.tenant = tenant
        self.email_service = EmailService()
        self.sms_service = SMSService()
        self.admin_service = TenantAdminService()
        self.admin_user = None


    def _create_tenant_admin(self):
        """Create tenant administrator - runs in tenant schema context."""
        try:
            # This runs within schema_context in execute_onboarding
            self.admin_user = self.admin_service.create_tenant_admin(self.tenant)
            if not self.admin_user:
                raise ValueError("Admin user creation returned None")
            logger.info(f"Admin user created: {self.admin_user.first_name}")

        except Exception as e:
            logger.error(f"Admin creation failed: {e}")
            raise

    def send_welcome_email(self):
        """Send welcome email with credentials."""
        if not self.admin_user:
            raise ValueError("Admin user not created yet")

        try:
            self.email_service.send_welcome_email(self.tenant, self.admin_user)
            logger.info(f"Welcome email sent to {self.admin_user.email}")
        except Exception as e:
            logger.error(f"Failed to send welcome email: {e}")
            raise

    def send_welcome_sms(self):
        """Send welcome SMS with credentials."""
        if not self.admin_user:
            raise ValueError("Admin user not created yet")

        try:
            self.sms_service.send_welcome_sms(self.tenant, self.admin_user)
            logger.info(f"Welcome SMS sent to {self.admin_user.phone_number}")
        except Exception as e:
            logger.error(f"Failed to send welcome SMS: {e}")
            raise

    def _finalize_onboarding(self):
        """Mark onboarding as complete."""
        try:
            with transaction.atomic():
                self.tenant.status = 'active'
                self.tenant.onboarding_completed_at = timezone.now()
                self.tenant.save(update_fields=['status', 'onboarding_completed_at'])
                logger.info(f"Tenant {self.tenant.schema_name} activated successfully")
        except Exception as e:
            logger.error(f"Finalization failed: {e}")
            raise
