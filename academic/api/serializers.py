from rest_framework import serializers
from ..models.course import (
    Course, CourseModule, ContentItem, ContentBlock, CourseOffering
)


class ContentBlockSerializer(serializers.ModelSerializer):
    """Serializer for ContentBlock."""

    class Meta:
        model = ContentBlock
        fields = [
            'id',
            'content_item',
            'block_type',
            'order',
            'content_json',
            'created_at',
            'updated_at',
        ]
        read_only_fields = ['created_at', 'updated_at']


class ContentItemSerializer(serializers.ModelSerializer):
    """Serializer for ContentItem."""
    blocks = ContentBlockSerializer(many=True, required=False)

    class Meta:
        model = ContentItem
        fields = [
            'id',
            'module',
            'title',
            'content_type',
            'content_url',
            'content_text',
            'body',
            'order',
            'duration_minutes',
            'is_published',
            'is_formative',
            'release_at',
            'hide_at',
            'blocks',
            'created_at',
            'updated_at',
        ]
        read_only_fields = ['created_at', 'updated_at']

    def create(self, validated_data):
        blocks_data = validated_data.pop('blocks', [])
        content_item = ContentItem.objects.create(**validated_data)
        for block_data in blocks_data:
            ContentBlock.objects.create(content_item=content_item, **block_data)
        return content_item

    def update(self, instance, validated_data):
        blocks_data = validated_data.pop('blocks', None)
        for attr, value in validated_data.items():
            setattr(instance, attr, value)
        instance.save()

        if blocks_data is not None:
            instance.blocks.all().delete()
            for block_data in blocks_data:
                ContentBlock.objects.create(content_item=instance, **block_data)

        return instance


class CourseModuleSerializer(serializers.ModelSerializer):
    """Serializer for CourseModule."""
    content_items = ContentItemSerializer(many=True, read_only=True)

    class Meta:
        model = CourseModule
        fields = [
            'id',
            'course',
            'title',
            'description',
            'order',
            'is_published',
            'content_items',
            'created_at',
            'updated_at',
        ]
        read_only_fields = ['created_at', 'updated_at']


class CourseSerializer(serializers.ModelSerializer):
    """Serializer for Course."""

    class Meta:
        model = Course
        fields = [
            'id',
            'institution',
            'department',
            'code',
            'title',
            'description',
            'learning_objectives',
            'credits',
            'level',
            'is_active',
            'created_at',
            'updated_at',
        ]
        read_only_fields = ['created_at', 'updated_at']


class CourseOfferingSerializer(serializers.ModelSerializer):
    """Serializer for CourseOffering."""

    class Meta:
        model = CourseOffering
        fields = [
            'id',
            'course',
            'course_code',
            'course_title',
            'term',
            'term_name',
            'section',
            'instructor',
            'instructor_name',
            'status',
            'capacity',
            'schedule_days',
            'schedule_start_time',
            'schedule_end_time',
            'location',
            'banner_image',
            'created_at',
            'updated_at',
        ]
