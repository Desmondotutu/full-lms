from django.contrib import admin
from .models import AdminSetting, PlatformBranding


@admin.register(AdminSetting)
class AdminSettingAdmin(admin.ModelAdmin):
    list_display = ['key', 'updated_by', 'updated_at']
    readonly_fields = ['updated_at']


@admin.register(PlatformBranding)
class PlatformBrandingAdmin(admin.ModelAdmin):
    list_display = ['platform_name', 'brand_color', 'updated_by', 'updated_at']
    readonly_fields = ['updated_at']

    def has_add_permission(self, request):
        # Singleton — the row is created by load()/migration, never added.
        return not PlatformBranding.objects.exists()

    def has_delete_permission(self, request, obj=None):
        return False
