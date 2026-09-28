from celery import shared_task
import logging
logger = logging.getLogger(__name__)
import traceback
from django_tenants.utils import schema_context

@shared_task(bind=True, autoretry_for=(Exception,), retry_kwargs={'max_retries': 3, 'countdown': 60})
def create_tenant_admin_and_notify(self, tenant_id):
    """
    Create tenant admin and send notifications.
    Simplified for AviatoLMS — no billing/invoice steps.
    """
    try:
        from onboarding.services import TenantOnboardingService
        from onboarding.utils import check_tenant_exists
        from tenants.models import Tenant


        tenant = check_tenant_exists(tenant_id)

        logger.info(f"Starting admin creation and notification for tenant ID {tenant_id} - {tenant.subdomain}")

        # Verify tenant is in active state
        if tenant.status != 'active':
            logger.warning(f"Tenant {tenant.subdomain} is not in active state (current: {tenant.status})")
            if tenant.status == 'failed':
                return f"Tenant {tenant.subdomain} is in failed state - skipping admin creation"
            else:
                raise Exception(f"Tenant {tenant.subdomain} not ready for admin creation (status: {tenant.status})")

        # Create service instance
        service = TenantOnboardingService(tenant)

        # Step 1: Create tenant admin within tenant schema context
        with schema_context(tenant.schema_name):
            service._create_tenant_admin()
            logger.info(f"Tenant admin created successfully for tenant ID {tenant_id}")

        # Step 2: Send welcome email
        try:
            service.send_welcome_email()
            logger.info(f"Welcome email sent for tenant ID {tenant_id}")
        except Exception as e:
            logger.error(f"Failed to send welcome email for tenant ID {tenant_id}: {str(e)}")
            # Don't fail the entire task for email failure

        # Step 3: Send welcome SMS
        try:
            service.send_welcome_sms()
            logger.info(f"Welcome SMS sent for tenant ID {tenant_id}")
        except Exception as e:
            logger.error(f"Failed to send welcome SMS for tenant ID {tenant_id}: {str(e)}")
            # Don't fail the entire task for SMS failure

        logger.info(f"Tenant onboarding completed successfully for {tenant.subdomain}")
        return f"Tenant admin created and notifications sent for {tenant.subdomain}"

    except Tenant.DoesNotExist:
        logger.warning(f"Tenant with ID {tenant_id} not found during admin creation")
        return f"Tenant with ID {tenant_id} not found"
    except Exception as e:
        logger.error(f"Error in tenant admin creation/notification for ID {tenant_id}: {str(e)}")
        logger.error(traceback.format_exc())
        raise
