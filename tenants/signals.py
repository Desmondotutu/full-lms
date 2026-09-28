from django.db.models.signals import post_save
from django.dispatch import receiver
from django.conf import settings
from .models import Tenant
import logging

logger = logging.getLogger(__name__)

@receiver(post_save, sender=Tenant)
def handle_tenant_creation(sender, instance, created, **kwargs):
    from onboarding.tasks import create_tenant_schema

  
    if created and instance.status == 'pending':
        logger.info(f"New tenant created: {instance.organization_name} ({instance.subdomain})")
        
        # Update status to 'creating' to indicate schema creation has started
        instance.status = 'creating'
        instance.save(update_fields=['status'])
        
        # Trigger async schema creation
        if getattr(settings, 'CELERY_TASK_ALWAYS_EAGER', False):
            # For testing or when Celery is not available
            create_tenant_schema.apply(args=[instance.id])
        else:
            # Async execution
            create_tenant_schema.delay(instance.id)
        
        logger.info(f"Schema creation task queued for tenant: {instance.subdomain}")
