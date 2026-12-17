from django.contrib import admin

from .models import (
    AIEvaluationResult,
    AIFeatureFlag,
    AIModel,
    AIUsageLog,
    ModelCard,
    PromptTemplate,
)


@admin.register(AIModel)
class AIModelAdmin(admin.ModelAdmin):
    list_display = ["display_name", "provider", "version", "deployment_status", "is_default"]
    list_filter = ["provider", "deployment_status", "is_default"]
    search_fields = ["display_name", "model_id", "provider"]


@admin.register(PromptTemplate)
class PromptTemplateAdmin(admin.ModelAdmin):
    list_display = ["name", "version", "capability", "is_active"]
    list_filter = ["capability", "is_active"]
    search_fields = ["name"]


@admin.register(AIEvaluationResult)
class AIEvaluationResultAdmin(admin.ModelAdmin):
    list_display = ["id", "evaluation_type", "status", "model", "confidence_score", "created_at"]
    list_filter = ["evaluation_type", "status"]
    search_fields = ["input_hash", "prompt_hash"]
    readonly_fields = ["input_hash", "prompt_hash", "output_hash", "created_at"]


@admin.register(AIFeatureFlag)
class AIFeatureFlagAdmin(admin.ModelAdmin):
    list_display = ["capability", "scope", "scope_id", "enabled"]
    list_filter = ["scope", "capability", "enabled"]


@admin.register(AIUsageLog)
class AIUsageLogAdmin(admin.ModelAdmin):
    list_display = ["model", "capability", "success", "latency_ms", "cost", "created_at"]
    list_filter = ["success", "capability"]
    readonly_fields = ["created_at"]


@admin.register(ModelCard)
class ModelCardAdmin(admin.ModelAdmin):
    list_display = ["model", "human_oversight_required", "published_at"]
    list_filter = ["human_oversight_required"]
