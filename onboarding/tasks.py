from celery import shared_task
from django.conf import settings
from django.db import connection, transaction
from django.core.management import call_command
from django.utils import timezone
from django_tenants.utils import schema_context
from tenants.models import Tenant, Domain
import logging
import traceback


# onboarding/tasks.py
logger = logging.getLogger(__name__)
platform_name = getattr(settings, 'PLATFORM_NAME', 'DefaultPlatform')
base_domain = getattr(settings, 'BASE_DOMAIN', 'localhost')

@shared_task(bind=True, autoretry_for=(Exception,), retry_kwargs={'max_retries': 3, 'countdown': 60})
def create_tenant_schema(self, tenant_id):
    from onboarding.utils import check_tenant_exists
    from onboarding.taskhandlers.create_and_notify_admin import create_tenant_admin_and_notify
    
    tenant = None
    schema_created = False
    domain_created = False
    
    try:
        # First, check if tenant exists before doing any work
        tenant = check_tenant_exists(tenant_id)
        if not tenant:
            logger.warning(f"Tenant with ID {tenant_id} does not exist.")
            return f"Tenant with ID {tenant_id} does not exist."

        with transaction.atomic():
            try:
                tenant = Tenant.objects.select_for_update().get(id=tenant_id)
            except Tenant.DoesNotExist:
                logger.warning(f"Tenant with ID {tenant_id} was deleted during task execution")
                return f"Tenant with ID {tenant_id} was deleted during execution"
            
            # Check if already processing
            if tenant.status == 'provisioning':
                logger.warning(f"Tenant {tenant.subdomain} is already being provisioned")
                return f"Tenant {tenant.subdomain} is already being provisioned"
            
            # Check if already completed
            if tenant.status == 'active':
                logger.info(f"Tenant {tenant.subdomain} is already active")
                return f"Tenant {tenant.subdomain} is already active"
            
            # Update status to provisioning
            tenant.status = 'provisioning'
            tenant.save(update_fields=['status'])
        
        logger.info(f"Starting schema creation for tenant: {tenant.subdomain}")
        
        # Create the database schema with transaction safety
        with transaction.atomic():
            with connection.cursor() as cursor:
                schema_name = tenant.schema_name
                # Check if schema already exists
                cursor.execute("""
                    SELECT schema_name FROM information_schema.schemata 
                    WHERE schema_name = %s
                """, [schema_name])
                
                if cursor.fetchone():
                    logger.info(f"Schema '{schema_name}' already exists")
                else:
                    cursor.execute(f'CREATE SCHEMA IF NOT EXISTS "{schema_name}"')
                    schema_created = True
                    logger.info(f"Database schema '{schema_name}' created successfully")
        
        # Run migrations for the new schema
        try:
            with schema_context(tenant.schema_name):
                call_command('migrate', verbosity=0, interactive=False)
                logger.info(f"Migrations completed for schema: {tenant.schema_name}")
        except Exception as e:
            logger.error(f"Migration failed for {tenant.schema_name}: {str(e)}")
            raise
        
        # Create domain if it doesn't exist
        domain_name = f"{tenant.subdomain}.{getattr(settings, 'BASE_DOMAIN', 'localhost')}"
        try:
            domain, created = Domain.objects.get_or_create(
                domain=domain_name,
                defaults={'tenant': tenant, 'is_primary': True}
            )
            domain_created = created
            
            if created:
                logger.info(f"Domain created: {domain_name}")
            else:
                logger.info(f"Domain already exists: {domain_name}")
        except Exception as e:
            logger.error(f"Domain creation failed for {domain_name}: {str(e)}")
            raise
        
        # Run any custom tenant setup here
        try:
            setup_tenant_defaults(tenant)
        except Exception as e:
            logger.error(f"Tenant defaults setup failed: {str(e)}")
            raise
        
        # Mark tenant as active
        with transaction.atomic():
            # Re-fetch tenant to ensure it still exists
            try:
                tenant = Tenant.objects.get(id=tenant_id)
                tenant.status = 'active'
                tenant.onboarding_completed_at = timezone.now()
                tenant.save(update_fields=['status', 'onboarding_completed_at'])
            except Tenant.DoesNotExist:
                logger.warning(f"Tenant {tenant_id} was deleted before marking as active")
                return f"Tenant {tenant_id} was deleted before completion"
        
        logger.info(f"Tenant setup completed successfully: {tenant.subdomain}")
        
        # Create Tenant Admin and handle onboarding sequentially
        # Add a small delay to ensure database consistency
        create_tenant_admin_and_notify.apply_async(args=[tenant_id], countdown=5)
        
        return f"Tenant {tenant.subdomain} created successfully"
        
    except Tenant.DoesNotExist:
        logger.warning(f"Tenant with ID {tenant_id} not found - will not retry")
        # Don't re-raise DoesNotExist to avoid retries
        return f"Tenant with ID {tenant_id} not found"
        
    except Exception as e:
        logger.error(f"Error creating tenant schema for ID {tenant_id}: {str(e)}")
        logger.error(traceback.format_exc())
        
        # Only perform rollback if we have a valid tenant reference
        if tenant and hasattr(tenant, 'subdomain'):
            try:
                # Clean up domain if it was created
                if domain_created and 'domain_name' in locals():
                    Domain.objects.filter(domain=domain_name).delete()
                    logger.info(f"Rolled back domain creation: {domain_name}")
                
                # Clean up schema if it was created
                if schema_created:
                    with connection.cursor() as cursor:
                        cursor.execute(f'DROP SCHEMA IF EXISTS "{tenant.schema_name}" CASCADE')
                    logger.info(f"Rolled back schema creation: {tenant.schema_name}")
                    
            except Exception as cleanup_error:
                logger.error(f"Error during rollback: {str(cleanup_error)}")
            
            # Update tenant status to failed
            try:
                with transaction.atomic():
                    # Re-fetch to ensure tenant still exists
                    current_tenant = Tenant.objects.filter(id=tenant_id).first()
                    if current_tenant:
                        current_tenant.status = 'failed'
                        current_tenant.save(update_fields=['status'])
            except Exception as status_error:
                logger.error(f"Failed to update tenant status: {str(status_error)}")
        
        # Re-raise the exception for Celery retry mechanism
        raise




def setup_tenant_defaults(tenant):
    """
    Set up default data for a new tenant.
    This runs within the tenant's schema context.
    """
    with schema_context(tenant.schema_name):
        try:
            with transaction.atomic():
                # Example: Create default user groups, permissions, settings, etc.
                # You can add your specific tenant initialization logic here
                
                # Example of creating default data:
                # from django.contrib.auth.models import Group
                # Group.objects.get_or_create(name='Administrators')
                # Group.objects.get_or_create(name='Users')
                
                logger.info(f"Default setup completed for tenant: {tenant.subdomain}")
                
        except Exception as e:
            logger.error(f"Error setting up defaults for tenant {tenant.subdomain}: {str(e)}")
            raise




