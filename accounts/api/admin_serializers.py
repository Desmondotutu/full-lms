"""DRF serializers for admin User/Group/Permission/Tenant/EnrollmentAudit management."""
from django.contrib.auth.models import Group, Permission
from rest_framework import serializers
from accounts.models.custom_user import CustomUser
from tenants.models import Tenant
from academic.models import EnrollmentAudit


class AdminUserSerializer(serializers.ModelSerializer):
    """Full user serializer for admin — includes all fields Django admin shows."""
    groups_display = serializers.SerializerMethodField()
    user_permissions_count = serializers.IntegerField(
        source="user_permissions.count", read_only=True
    )

    class Meta:
        model = CustomUser
        fields = [
            "id", "staff_id", "email", "first_name", "last_name",
            "phone_number", "role",
            "is_active", "is_staff", "is_superuser",
            "is_email_verified", "is_phone_verified",
            "is_global_user", "legal_hold",
            "groups", "groups_display",
            "user_permissions_count",
            "last_login", "date_joined",
        ]
        read_only_fields = ["id", "last_login", "date_joined"]

    def get_groups_display(self, obj):
        return [g.name for g in obj.groups.all()]


class AdminUserCreateSerializer(serializers.ModelSerializer):
    """Serializer for creating users — requires password."""
    password = serializers.CharField(write_only=True, min_length=8)

    class Meta:
        model = CustomUser
        fields = [
            "id", "staff_id", "email", "password",
            "first_name", "last_name", "phone_number", "role",
            "is_active", "is_staff", "is_superuser",
            "is_global_user", "groups",
        ]
        read_only_fields = ["id"]

    def create(self, validated_data):
        password = validated_data.pop("password")
        groups = validated_data.pop("groups", [])
        user = CustomUser(**validated_data)
        user.set_password(password)
        user.save()
        if groups:
            user.groups.set(groups)
        return user


class GroupSerializer(serializers.ModelSerializer):
    permissions_count = serializers.IntegerField(
        source="permissions.count", read_only=True
    )

    class Meta:
        model = Group
        fields = ["id", "name", "permissions", "permissions_count"]


class PermissionSerializer(serializers.ModelSerializer):
    content_type_display = serializers.CharField(
        source="content_type.__str__", read_only=True
    )

    class Meta:
        model = Permission
        fields = ["id", "name", "codename", "content_type", "content_type_display"]


class TenantSerializer(serializers.ModelSerializer):
    domains_count = serializers.SerializerMethodField()

    class Meta:
        model = Tenant
        fields = [
            "id", "schema_name", "subdomain", "organization_name",
            "account_number", "organization_email",
            "first_name", "last_name", "phone_number",
            "edition", "status", "is_active",
            "allow_instructor_course_creation",
            "domains_count",
            "onboarding_completed_at",
        ]
        read_only_fields = ["id", "schema_name", "account_number", "onboarding_completed_at"]

    def get_domains_count(self, obj):
        try:
            return obj.domains.count()
        except Exception:
            return 0


class EnrollmentAuditSerializer(serializers.ModelSerializer):
    student_name = serializers.SerializerMethodField()
    course_code = serializers.SerializerMethodField()
    actor_name = serializers.SerializerMethodField()

    class Meta:
        model = EnrollmentAudit
        fields = [
            "id", "enrollment",
            "student_name", "course_code",
            "actor", "actor_name",
            "action", "prior_status", "new_status",
            "reason", "timestamp",
        ]
        read_only_fields = ["id", "timestamp"]

    def get_student_name(self, obj):
        try:
            return obj.enrollment.student.get_full_name()
        except Exception:
            return "—"

    def get_course_code(self, obj):
        try:
            return obj.enrollment.course_offering.course.code
        except Exception:
            return "—"

    def get_actor_name(self, obj):
        try:
            return obj.actor.get_full_name() if obj.actor else "System"
        except Exception:
            return "System"
