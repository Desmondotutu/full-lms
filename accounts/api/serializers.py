"""DRF serializers for auth endpoints."""
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import serializers
from accounts.models.custom_user import CustomUser


class LoginSerializer(serializers.Serializer):
    email = serializers.EmailField()
    password = serializers.CharField(write_only=True)


class UserSerializer(serializers.Serializer):
    id = serializers.IntegerField(read_only=True)
    email = serializers.EmailField(read_only=True)
    first_name = serializers.CharField(read_only=True)
    last_name = serializers.CharField(read_only=True)
    role = serializers.CharField(read_only=True)
    staff_id = serializers.CharField(read_only=True)


class UserUpdateSerializer(serializers.ModelSerializer):
    class Meta:
        model = CustomUser
        fields = ["first_name", "last_name"]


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
