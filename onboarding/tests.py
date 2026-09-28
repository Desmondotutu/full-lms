from celery import shared_task
from django.db import transaction
import logging

logger = logging.getLogger(__name__)

@shared_task(bind=True, max_retries=3)
def process_tenant_onboarding(self, tenant_id):
    """Main onboarding orchestration task"""
    try:
        from tenants.models import Tenant
        tenant = Tenant.objects.get(id=tenant_id)
        
        # Use service to handle the process
        from .services import TenantOnboardingService
        service = TenantOnboardingService(tenant)
        service.execute_onboarding()
        
    except Exception as exc:
        logger.error(f"Tenant onboarding failed for ID {tenant_id}: {exc}")
        # Retry with exponential backoff
        raise self.retry(exc=exc, countdown=60 * (2 ** self.request.retries))
