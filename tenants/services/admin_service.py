from django.contrib.auth import get_user_model
from django.utils.crypto import get_random_string
from django_tenants.utils import schema_context


class TenantAdminService:
    """Service for managing tenant administrators"""

    def create_tenant_admin(self, tenant):
        User = get_user_model()
        raw_password = get_random_string(10)
        staff_id = f"ADM-{get_random_string(6).upper()}"

        with schema_context(tenant.schema_name):
            admin_user = User.objects.create_tenant_admin(
                email=tenant.organization_email,
                password=raw_password,
                first_name=tenant.first_name,
                last_name=tenant.last_name,
                phone_number=tenant.phone_number,
                staff_id=staff_id,
            )
            # Attach plain password and staff_id to user instance (non-persistent)
            admin_user._raw_password = raw_password
            admin_user._staff_id = staff_id

        return admin_user  # Only return the user, with raw password attached as temporary property
