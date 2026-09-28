from django.contrib import admin
from django.utils.translation import gettext_lazy as _
from tenants.models import Tenant

@admin.register(Tenant)
class TenantAdmin(admin.ModelAdmin):
    list_display = ('organization_name','account_number', 'subdomain', 'organization_email','first_name','last_name','is_active')
    search_fields = ('organization_name', 'subdomain', 'organization_email')