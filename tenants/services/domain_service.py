from django.conf import settings
base_domain = settings.BASE_DOMAIN
from tenants.models import Domain


class DomainService:
    def create_tenant_domain(self, tenant):   # ✅ Accept tenant as parameter
        from django.conf import settings
        base_domain = settings.BASE_DOMAIN

        full_domain = f"{tenant.subdomain}.{base_domain}"
        domain, created = Domain.objects.get_or_create(
            domain=full_domain,
            tenant=tenant,
            is_primary=True
        )
        if created:
            print(f"Domain {full_domain} created for tenant {tenant.subdomain}")
        else:
            print(f"Domain {full_domain} already exists for tenant {tenant.subdomain}")
        return domain

