"""Serializers for Hospitality & Property."""

from rest_framework import serializers

from hospitality.models import (
    Booking,
    Contact,
    HospitalityAsset,
    HousekeepingTask,
    Inquiry,
)


class ContactSerializer(serializers.ModelSerializer):
    class Meta:
        model = Contact
        fields = [
            "id",
            "full_name",
            "guest_segment",
            "phone",
            "email",
            "organization",
            "nationality",
            "identity_doc_type",
            "identity_doc_number",
            "identity_verified",
            "identity_verified_at",
            "notes",
            "created_at",
            "updated_at",
        ]
        read_only_fields = [
            "id",
            "identity_verified",
            "identity_verified_at",
            "created_at",
            "updated_at",
        ]


class InquirySerializer(serializers.ModelSerializer):
    contact_name = serializers.CharField(source="contact.full_name", read_only=True)

    class Meta:
        model = Inquiry
        fields = [
            "id",
            "channel",
            "subject",
            "notes",
            "received_at",
            "contact",
            "contact_name",
            "stage",
            "action_required",
            "closed_reason",
            "created_at",
            "updated_at",
        ]
        read_only_fields = [
            "id",
            "stage",
            "action_required",
            "closed_reason",
            "created_at",
            "updated_at",
        ]



class HospitalityAssetSerializer(serializers.ModelSerializer):
    class Meta:
        model = HospitalityAsset
        fields = [
            "id",
            "name",
            "category",
            "status",
            "rate",
            "location",
            "capacity",
            "is_active",
            "notes",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["id", "status", "created_at", "updated_at"]


class BookingSerializer(serializers.ModelSerializer):
    contact_name = serializers.CharField(source="contact.full_name", read_only=True)
    asset_name = serializers.CharField(source="asset.name", read_only=True)
    asset_category = serializers.CharField(source="asset.category", read_only=True)

    class Meta:
        model = Booking
        fields = [
            "id",
            "booking_no",
            "contact",
            "contact_name",
            "asset",
            "asset_name",
            "asset_category",
            "checkin_window_start",
            "checkin_window_end",
            "arrival_status",
            "stage",
            "training_session_ref",
            "trainee",
            "identity_verified",
            "confirmed_at",
            "checked_in_at",
            "checked_out_at",
            "cancelled_at",
            "damage_found",
            "audit_notes",
            "audit_recorded_at",
            "notes",
            "created_at",
            "updated_at",
        ]
        read_only_fields = [
            "id",
            "booking_no",
            "arrival_status",
            "stage",
            "identity_verified",
            "confirmed_at",
            "checked_in_at",
            "checked_out_at",
            "cancelled_at",
            "damage_found",
            "audit_notes",
            "audit_recorded_at",
            "created_at",
            "updated_at",
        ]



class HousekeepingTaskSerializer(serializers.ModelSerializer):
    asset_name = serializers.CharField(source="asset.name", read_only=True)

    class Meta:
        model = HousekeepingTask
        fields = [
            "id",
            "asset",
            "asset_name",
            "booking",
            "task_type",
            "status",
            "notes",
            "completed_at",
            "created_at",
            "updated_at",
        ]
        read_only_fields = [
            "id",
            "status",
            "completed_at",
            "created_at",
            "updated_at",
        ]
