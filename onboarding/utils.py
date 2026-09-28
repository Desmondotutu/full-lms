import logging
from tenants.models import Tenant

logger = logging.getLogger(__name__)

def check_tenant_exists(tenant_id):
    try:
        tenant = Tenant.objects.get(id=tenant_id)
        return tenant
    except Tenant.DoesNotExist:
        logger.warning(f"Tenant with ID {tenant_id} does not exist.")
        return None
