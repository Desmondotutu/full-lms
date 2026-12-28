"""DRF serializers for auth endpoints."""
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import serializers
from accounts.models.custom_user import CustomUser
from accounts.models.custom_user_profile import Profile


class LoginSerializer(serializers.Serializer):
    email = serializers.EmailField()
    password = serializers.CharField(write_only=True)


def avatar_url_for_profile(profile) -> str:
    """Absolute URL of a Profile's photo ('' when unset) — cache-safe: callers
    holding a freshly saved Profile instance get the authoritative URL."""
    if not profile or not getattr(profile, 'avatar', None):
        return ''
    try:
        return profile.avatar.url
    except Exception:
        return ''


def avatar_url_for(user) -> str:
    """Absolute URL of the user's profile photo ('' when unset)."""
    if user is None or getattr(user, 'is_anonymous', False):
        return ''
    return avatar_url_for_profile(getattr(user, 'profile', None))


class UserMiniSerializer(serializers.Serializer):
    """The everywhere-user: identity + avatar for chats, rosters, menus."""

    id = serializers.IntegerField(read_only=True)
    first_name = serializers.CharField(read_only=True)
    last_name = serializers.CharField(read_only=True)
    role = serializers.CharField(read_only=True)
    avatar_url = serializers.SerializerMethodField()

    def get_avatar_url(self, obj) -> str:
        return avatar_url_for(obj)


class UserSerializer(serializers.Serializer):
    id = serializers.IntegerField(read_only=True)
    email = serializers.EmailField(read_only=True)
    first_name = serializers.CharField(read_only=True)
    last_name = serializers.CharField(read_only=True)
    role = serializers.CharField(read_only=True)
    staff_id = serializers.CharField(read_only=True)
    avatar_url = serializers.SerializerMethodField()
    # Every system role the user holds (primary first, retired slugs
    # resolved). The SPA needs the whole set to build its navigation, not
    # just the primary role — a Student in one course who is also a Grader
    # elsewhere should see both surfaces. Kept beside `role` rather than
    # replacing it so no existing consumer changes behaviour.
    all_roles = serializers.SerializerMethodField()
    # Effective permission strings (role union + explicit CustomRole
    # grants). The SPA gates menus/routes on these, so an explicitly
    # granted hospitality/inventory/AI user sees the desk they were
    # granted — role slugs alone cannot express that (28 Dec 2026).
    permissions = serializers.SerializerMethodField()

    def get_avatar_url(self, obj) -> str:
        return avatar_url_for(obj)

    def get_all_roles(self, obj) -> list[str]:
        from core_platform.rbac import effective_system_roles

        return effective_system_roles(obj)

    def get_permissions(self, obj) -> list[str]:
        from core_platform.rbac import effective_permissions

        return sorted(p.value for p in effective_permissions(obj))


class ProfileSerializer(serializers.ModelSerializer):
    """Editable profile fields — nested under /api/auth/me/."""

    class Meta:
        model = Profile
        fields = [
            'avatar', 'bio', 'job_title', 'pronouns',
            'phone_number_secondary', 'timezone',
            'website_url', 'linkedin_url', 'office_location',
            # Global Views spec §2 — Additional / Contact / Job information
            'pronunciation', 'gender', 'middle_name', 'education_level',
            'business_fax', 'company', 'department', 'address',
            'date_of_birth',
        ]
        read_only_fields = []
        extra_kwargs = {
            'avatar': {'required': False, 'allow_null': True},
        }

    def validate_avatar(self, upload):
        # Per-file upload quota (P3 H10).
        from core_platform.quotas import QuotaExceeded, validate_upload_size

        if upload:
            try:
                validate_upload_size(upload)
            except QuotaExceeded as exc:
                raise serializers.ValidationError(str(exc))
        return upload

    def validate_timezone(self, value: str) -> str:
        if not value or value == 'UTC':
            return value or 'UTC'
        import zoneinfo
        try:
            zoneinfo.ZoneInfo(value)
        except Exception:
            raise serializers.ValidationError('Unknown IANA timezone.')
        return value

    def update(self, instance, validated_data):
        # Explicit photo removal: avatar=null clears the file.
        if 'avatar' in validated_data and validated_data['avatar'] is None:
            if instance.avatar:
                instance.avatar.delete(save=False)
            instance.avatar = None
            validated_data.pop('avatar')
        elif 'avatar' in validated_data and instance.avatar:
            # Replacing an existing photo: the new file is written during
            # save() below; once that succeeds, remove the orphaned old file
            # via storage directly — FieldFile.delete() would also null the
            # field on this instance and clobber the fresh pointer.
            old_name = instance.avatar.name
            instance = super().update(instance, validated_data)
            new_name = instance.avatar.name if instance.avatar else None
            if old_name and new_name and old_name != new_name:
                instance.avatar.storage.delete(old_name)
            return instance
        return super().update(instance, validated_data)


class UserUpdateSerializer(serializers.ModelSerializer):
    phone_number = serializers.CharField(required=False, allow_blank=True, allow_null=True)

    class Meta:
        model = CustomUser
        fields = ['first_name', 'last_name', 'middle_name', 'phone_number']

    def validate_phone_number(self, value):
        # Unique column that is commonly NULL/'' — blank out empties.
        return value or None


class ChangePasswordSerializer(serializers.Serializer):
    """Self-service password change — requires the current password."""

    current_password = serializers.CharField(write_only=True, trim_whitespace=False)
    new_password = serializers.CharField(write_only=True, trim_whitespace=False)
    confirm_password = serializers.CharField(write_only=True, trim_whitespace=False)

    default_error_messages = {
        "wrong_current": "Current password is incorrect.",
        "same_password": "New password must be different from the current password.",
        "mismatch": "New password and confirmation do not match.",
    }

    def validate_current_password(self, value: str) -> str:
        user = self.context["request"].user
        if not user.check_password(value):
            raise serializers.ValidationError(self.error_messages["wrong_current"])
        return value

    def validate(self, attrs: dict) -> dict:
        user = self.context["request"].user
        new_password = attrs["new_password"]

        if new_password == attrs["current_password"]:
            raise serializers.ValidationError(
                {"new_password": [self.error_messages["same_password"]]}
            )
        if new_password != attrs["confirm_password"]:
            raise serializers.ValidationError(
                {"confirm_password": [self.error_messages["mismatch"]]}
            )

        # Enforce the project's AUTH_PASSWORD_VALIDATORS (length, common, etc.)
        try:
            validate_password(new_password, user=user)
        except DjangoValidationError as exc:
            raise serializers.ValidationError({"new_password": list(exc.messages)})
        return attrs

    def save(self, **kwargs) -> CustomUser:
        user = self.context["request"].user
        user.set_password(self.validated_data["new_password"])
        user.save(update_fields=["password"])
        return user


class LanguagePackRequestSerializer(serializers.ModelSerializer):
    """One instructor language-pack request (§15.1 gap #1)."""

    offering_name = serializers.SerializerMethodField()
    requested_by_email = serializers.CharField(
        source="requested_by.email", read_only=True,
    )
    decided_by_email = serializers.SerializerMethodField()

    class Meta:
        from accounts.models.language_pack import LanguagePackRequest

        model = LanguagePackRequest
        fields = [
            "id", "offering", "offering_name", "requested_by_email",
            "language", "note", "status", "decided_by_email",
            "decision_note", "decided_at", "created_at",
        ]
        read_only_fields = [
            "id", "offering_name", "requested_by_email", "decided_by_email",
            "status", "decided_by_email", "decision_note", "decided_at",
            "created_at",
        ]

    def get_offering_name(self, obj):
        offering = obj.offering
        return str(offering) if offering else ""

    def get_decided_by_email(self, obj):
        return obj.decided_by.email if obj.decided_by_id else ""
