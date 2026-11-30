from django.contrib import admin

from .models import (
    WorkflowRule,
    WorkflowRuleExecution,
    WorkflowTemplate,
    WorkflowVersion,
)


class WorkflowVersionInline(admin.TabularInline):
    model = WorkflowVersion
    extra = 0
    readonly_fields = ("version_number", "is_current", "created_by", "created_at")
    can_delete = False


@admin.register(WorkflowTemplate)
class WorkflowTemplateAdmin(admin.ModelAdmin):
    list_display = ("name", "department", "is_active", "author", "current_version")
    list_filter = ("is_active", "department")
    search_fields = ("name", "description")
    inlines = [WorkflowVersionInline]
    readonly_fields = ("created_at", "updated_at")


@admin.register(WorkflowVersion)
class WorkflowVersionAdmin(admin.ModelAdmin):
    list_display = ("template", "version_number", "is_current", "created_by", "created_at")
    list_filter = ("is_current",)
    search_fields = ("template__name",)


@admin.register(WorkflowRule)
class WorkflowRuleAdmin(admin.ModelAdmin):
    list_display = ("name", "version", "context_kind", "enabled", "created_by", "created_at")
    list_filter = ("enabled", "context_kind")
    search_fields = ("name",)
    readonly_fields = ("created_at", "updated_at")


@admin.register(WorkflowRuleExecution)
class WorkflowRuleExecutionAdmin(admin.ModelAdmin):
    list_display = ("rule", "event_key", "status", "created_at")
    list_filter = ("status",)
    search_fields = ("event_key", "event_id")
    readonly_fields = ("rule", "event_id", "event_key", "status", "result", "created_at")
    can_delete = False

    def has_add_permission(self, request):
        return False  # append-only: created by the engine, not the admin
