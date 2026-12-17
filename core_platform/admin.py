from django.contrib import admin

from .models import AdminSetting


@admin.register(AdminSetting)
class AdminSettingAdmin(admin.ModelAdmin):
    list_display = ["key", "updated_by", "updated_at"]
    readonly_fields = ["updated_at"]
