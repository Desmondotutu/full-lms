"""
DRF serializers for Course Catalog models (TG-2.2).
"""
from rest_framework import serializers
from academic.models import (
    Course, CourseOffering, CourseModule, ContentItem, ContentBlock, CourseVersion,
)


def strip_kc_answers(content_json):
    """Copy of a block payload with knowledge-check answers removed.

    Learners must never receive ``correct_index``/``explanation`` before
    answering — feedback comes from the answer endpoint after submission.
    """
    import copy

    cleaned = copy.deepcopy(content_json or {})
    for question in cleaned.get("questions") or []:
        if isinstance(question, dict):
            question.pop("correct_index", None)
            question.pop("explanation", None)
    return cleaned


def _viewer_is_course_staff(context, course_id) -> bool:
    """Staff check cached on the serializer context (one query per request)."""
    cache = context.setdefault("_kc_staff_cache", {})
    if course_id not in cache:
        request = context.get("request")
        user = getattr(request, "user", None)
        if user is None or not getattr(user, "is_authenticated", False):
            cache[course_id] = False
        else:
            from academic.models.course import Course
            from academic.services.content_delivery_service import is_course_staff

            course = Course.objects.filter(pk=course_id).first()
            cache[course_id] = bool(course and is_course_staff(user, course))
    return cache[course_id]


class ContentBlockSerializer(serializers.ModelSerializer):
    """Serializer for ContentBlock (block-based document editing)."""

    class Meta:
        model = ContentBlock
        fields = [
            "id", "content_item", "block_type", "order", "content_json",
            "created_at", "updated_at",
        ]
        read_only_fields = ["id", "created_at", "updated_at"]

    def validate_content_json(self, value):
        from academic.services.html_sanitize import sanitize_block_content

        block_type = self.initial_data.get("block_type") or getattr(
            self.instance, "block_type", "",
        )
        return sanitize_block_content(block_type, value or {})

    def to_representation(self, instance):
        data = super().to_representation(instance)
        if instance.block_type == "knowledge-check":
            course_id = instance.content_item.module.course_id
            if not _viewer_is_course_staff(self.context, course_id):
                data["content_json"] = strip_kc_answers(data["content_json"])
        return data


class CourseSerializer(serializers.ModelSerializer):
    """Detail representation.

    ``viewer`` describes the requesting user's standing *in this course*
    (member / staff / learner, plus their course-level role slugs), so the
    course view can decide which tabs to render and whether to show editing
    affordances without a second round-trip. It is computed from
    ``academic.services.course_access`` — the same resolver the API
    permissions use — so the UI's idea of "can I edit this" cannot drift
    from the server's.
    """

    viewer = serializers.SerializerMethodField()

    class Meta:
        model = Course
        fields = [
            "id", "institution", "department", "program", "code", "title",
            "description", "learning_objectives", "credits", "level",
            "grading_scale", "is_active", "progress_tracking_enabled",
            "created_at", "updated_at",
            "viewer",
        ]
        read_only_fields = ["id", "created_at", "updated_at"]

    def validate(self, attrs):
        """T-PG-01: every course belongs to exactly one programme.

        The caller may name one; otherwise the institution's default
        programme is used, so a catalogue entry can never be created
        silently programme-less.
        """
        institution = attrs.get("institution") or getattr(
            self.instance, "institution", None,
        )
        # Create only: an update that leaves `program` out must not reset it.
        if self.instance is None and not attrs.get("program") and institution is not None:
            from academic.management.commands.assign_course_programs import (
                default_program_for_institution,
            )
            attrs["program"] = default_program_for_institution(institution)
        return attrs

    def create(self, validated_data):
        return super().create(validated_data)

    def get_viewer(self, obj) -> dict:
        from academic.services.course_access import (
            can_create_courses, can_delete_courses, course_access,
        )

        request = self.context.get("request")
        user = getattr(request, "user", None)
        access = course_access(user, obj.id)
        return {
            "is_member": access.is_member,
            "is_staff": access.is_staff,
            "is_learner": access.is_learner,
            "course_roles": list(access.course_roles),
            "system_roles": list(access.system_roles),
            "permissions": sorted(p.value for p in access.permissions),
            # Catalogue authority is reported separately from is_staff so
            # the course view can offer "delete this course" only to the
            # people who may actually do it. A Student who is this course's
            # instructor is staff here and still cannot delete the course.
            "can_delete_course": can_delete_courses(user),
            "can_create_courses": can_create_courses(
                user, getattr(request, "tenant", None),
            ),
        }


class CourseListSerializer(serializers.ModelSerializer):
    """Compact representation for list views."""
    institution_name = serializers.CharField(source="institution.name", read_only=True)
    department_name = serializers.CharField(source="department.name", read_only=True)
    favorited = serializers.SerializerMethodField()
    # Banner for the card grid. Images live on CourseOffering (a course can
    # be offered many times), so the list surfaces the most recently updated
    # offering that actually has one — otherwise every card falls back to
    # the gradient and the banner set in Display Settings looks lost.
    banner_image = serializers.SerializerMethodField()
    banner_alt_text = serializers.SerializerMethodField()
    banner_is_decorative = serializers.SerializerMethodField()
    section = serializers.SerializerMethodField()
    term_name = serializers.SerializerMethodField()
    offering_count = serializers.SerializerMethodField()
    # Programme category (AMT/AVM/FDK/…) for catalogue browsing (P3 A9).
    program_code = serializers.CharField(
        source="program.code", read_only=True, default=None,
    )
    program_name = serializers.CharField(
        source="program.name", read_only=True, default=None,
    )
    # Course theme of the representative offering (P3 H6b), same source as
    # the banner so card and course header agree.
    theme_color = serializers.SerializerMethodField()
    banner_style = serializers.SerializerMethodField()
    viewer_is_member = serializers.SerializerMethodField()

    class Meta:
        model = Course
        fields = [
            "id", "code", "title", "credits", "level",
            "institution_name", "department_name", "is_active", "favorited",
            "banner_image", "banner_alt_text", "banner_is_decorative",
            "section", "term_name", "offering_count",
            "program", "program_code", "program_name",
            "theme_color", "banner_style", "viewer_is_member",
        ]

    def get_viewer_is_member(self, obj) -> bool:
        ids = self.context.get("member_course_ids")
        return obj.id in ids if ids else False

    def get_favorited(self, obj) -> bool:
        favorites = self.context.get("favorite_course_ids")
        return obj.id in favorites if favorites else False

    #: Attribute populated by the Prefetch(to_attr=...) in
    #: CourseViewSet.get_queryset. Named so the viewset and this serializer
    #: cannot drift apart silently — the fallback below keeps the serializer
    #: working when it is used outside that queryset.
    PREFETCH_ATTR = "card_offerings"

    def _primary_offering(self, obj):
        """The offering whose banner/section the card shows.

        Prefetched as ``card_offerings`` (all of the course's offerings,
        newest first) so a list of 500 courses is two queries, not 501. The
        banner wins over recency: a course with a banner on an older section
        should still show it.
        """
        offerings = getattr(obj, self.PREFETCH_ATTR, None)
        if offerings is None:
            offerings = list(
                obj.offerings.select_related("term").order_by("-updated_at")
            )
        for off in offerings:
            if off.banner_image:
                return off
        return offerings[0] if offerings else None

    def get_banner_image(self, obj):
        off = self._primary_offering(obj)
        return off.banner_image.url if off and off.banner_image else None

    def get_banner_alt_text(self, obj):
        off = self._primary_offering(obj)
        return off.banner_alt_text if off else ""

    def get_banner_is_decorative(self, obj):
        off = self._primary_offering(obj)
        return bool(off.banner_is_decorative) if off else False

    def get_section(self, obj):
        off = self._primary_offering(obj)
        return off.section if off else None

    def get_term_name(self, obj):
        off = self._primary_offering(obj)
        return off.term.name if off else None

    def get_theme_color(self, obj):
        off = self._primary_offering(obj)
        return off.theme_color if off else ""

    def get_banner_style(self, obj):
        off = self._primary_offering(obj)
        return off.banner_style if off else "gradient"

    def get_offering_count(self, obj):
        offerings = getattr(obj, self.PREFETCH_ATTR, None)
        return len(offerings) if offerings is not None else obj.offerings.count()


class CourseOfferingDisplaySettingsSerializer(serializers.ModelSerializer):
    """PATCH-only serializer for the Display Settings panel (Instructor Course
    View spec §7): banner/course-image replace+remove with alt text and the
    decorative flag. Separated from the main serializer so uploads can't
    sneak through unrelated update paths."""

    remove_banner = serializers.BooleanField(write_only=True, required=False)
    remove_image = serializers.BooleanField(write_only=True, required=False)

    class Meta:
        model = CourseOffering
        fields = [
            "banner_image", "remove_banner",
            "banner_alt_text", "banner_is_decorative",
            "course_image", "remove_image",
            "course_image_alt_text", "course_image_is_decorative",
            "roster_visible_to_students",
            "theme_color", "banner_style",
        ]
        read_only_fields = []
        extra_kwargs = {
            "banner_image": {"required": False, "allow_null": True},
            "course_image": {"required": False, "allow_null": True},
        }

    def validate_theme_color(self, value):
        from academic.models.course import THEME_COLOR_RE

        value = (value or "").strip()
        if value and not THEME_COLOR_RE.match(value):
            raise serializers.ValidationError(
                "Theme colour must be a hex colour like #003366."
            )
        return value.upper() if value else ""

    def validate(self, attrs):
        # Quota gate (P3 H10): per-file max + per-course storage, crediting
        # the image being replaced.
        for image_key in ("banner_image", "course_image"):
            upload = attrs.get(image_key)
            if upload:
                from core_platform.quotas import QuotaExceeded, validate_upload_size

                try:
                    validate_upload_size(upload)
                    if self.instance is not None:
                        from academic.services.storage_quota import check_course_quota

                        replacing = 0
                        current = getattr(self.instance, image_key, None)
                        if current:
                            try:
                                replacing = current.size or 0
                            except Exception:
                                replacing = 0
                        check_course_quota(
                            self.instance.course, upload.size or 0,
                            replacing_bytes=replacing,
                        )
                except QuotaExceeded as exc:
                    raise serializers.ValidationError({image_key: str(exc)})
        # A newly uploaded NON-decorative image requires alt text (spec §7.5).
        for image_key, alt_key, deco_key in (
            ("banner_image", "banner_alt_text", "banner_is_decorative"),
            ("course_image", "course_image_alt_text", "course_image_is_decorative"),
        ):
            new_image = attrs.get(image_key)
            if new_image:
                is_deco = attrs.get(
                    deco_key,
                    getattr(self.instance, deco_key, False) if self.instance else False,
                )
                if not is_deco:
                    alt = attrs.get(alt_key, "")
                    if not (alt or "").strip():
                        raise serializers.ValidationError(
                            {alt_key: "Alternative text is required unless the image is marked decorative."}
                        )
        return attrs

    def update(self, instance, validated_data):
        remove_banner = validated_data.pop("remove_banner", False)
        remove_image = validated_data.pop("remove_image", False)
        if remove_banner and instance.banner_image:
            instance.banner_image.delete(save=False)
            instance.banner_image = None
        if remove_image and instance.course_image:
            instance.course_image.delete(save=False)
            instance.course_image = None
        for field, value in validated_data.items():
            setattr(instance, field, value)
        instance.save()
        return instance


class CourseOfferingSerializer(serializers.ModelSerializer):
    course_code = serializers.CharField(source="course.code", read_only=True)
    course_title = serializers.CharField(source="course.title", read_only=True)
    term_name = serializers.CharField(source="term.name", read_only=True)
    enrollment_count = serializers.IntegerField(read_only=True)
    # Self-enrollment flags (row #12) — the access code itself is never exposed
    requires_access_code = serializers.SerializerMethodField()
    instructor_name = serializers.SerializerMethodField()
    viewer_role = serializers.SerializerMethodField()

    def get_viewer_role(self, obj) -> str:
        """The requesting user's own role *in this section*, or ``""``.

        ``CourseViewer`` answers "what may I do in this course?". A course
        with several sections needs the narrower question, because a
        timetable, a roster and a calendar belong to one section: the course
        view opens the section whose ``viewer_role`` is non-empty rather than
        whichever row came back first, which showed a student or a TA another
        section's timetable.

        A teaching role wins over an enrolment — someone who both teaches and
        takes a section should land on the one they teach. The values come
        from annotations the offerings list adds (see
        ``CourseOfferingViewSet.get_queryset``), so this costs no query per
        row; a freshly created offering has neither and simply reports the
        primary-instructor case.
        """
        request = self.context.get("request")
        user = getattr(request, "user", None)
        if not user or not user.is_authenticated:
            return ""
        if obj.instructor_id and obj.instructor_id == user.id:
            return "instructor"
        role = getattr(obj, "viewer_teaching_role", None)
        if role:
            return role
        if getattr(obj, "viewer_is_enrolled", False):
            return "student"
        return ""

    def get_requires_access_code(self, obj) -> bool:
        return bool((obj.access_code or "").strip())

    def get_instructor_name(self, obj):
        return obj.instructor.get_full_name() if obj.instructor_id else None

    class Meta:
        model = CourseOffering
        fields = [
            "id", "course", "course_code", "course_title", "term", "term_name",
            "section", "instructor", "instructor_name", "viewer_role",
            "status", "capacity",
            "waitlist_capacity", "schedule_days", "schedule_start_time",
            "schedule_end_time", "location", "banner_image",
            "banner_alt_text", "banner_is_decorative",
            "course_image", "course_image_alt_text", "course_image_is_decorative",
            "roster_visible_to_students", "theme_color", "banner_style",
            "self_enrollment_enabled", "requires_access_code", "enrollment_count",
            "created_at", "updated_at",
        ]
        read_only_fields = ["id", "created_at", "updated_at"]


class CourseModuleSerializer(serializers.ModelSerializer):
    content_count = serializers.SerializerMethodField()
    depth = serializers.SerializerMethodField()

    class Meta:
        model = CourseModule
        fields = [
            "id", "course", "parent", "title", "description", "order",
            "is_required", "is_published", "release_at", "hide_at", "appearance",
            "container_type", "thumbnail", "forced_sequence", "progress_tracking_enabled",
            "depth", "content_count", "created_at", "updated_at",
        ]
        read_only_fields = ["id", "created_at", "updated_at"]

    def get_content_count(self, obj):
        # Recursive (child folders included) and role-aware: students
        # must not be told a count that includes drafts they cannot see.
        from academic.models import ContentItem, CourseModule

        request = self.context.get("request")
        user = getattr(request, "user", None)
        learner = (
            user is not None and user.is_authenticated
            and getattr(user, "role", "") in ("student", "guest", "observer")
        )
        module_ids = {obj.id}
        frontier = [obj.id]
        children = {}
        for mid, parent_id in CourseModule.objects.filter(
            course_id=obj.course_id,
        ).values_list("id", "parent_id"):
            children.setdefault(parent_id, []).append(mid)
        while frontier:
            current = frontier.pop()
            for child in children.get(current, []):
                if child not in module_ids:
                    module_ids.add(child)
                    frontier.append(child)
        qs = ContentItem.objects.filter(module_id__in=module_ids)
        if learner:
            qs = qs.filter(is_published=True)
        return qs.count()

    def get_depth(self, obj):
        return obj.depth()

    def validate_parent(self, value):
        # Cross-course parents are refused here (and again in the model) so a
        # bad id fails validation, not integrity.
        if value is not None and self.initial_data.get("course") is not None:
            if value.course_id != self.initial_data.get("course"):
                raise serializers.ValidationError(
                    "A parent module must belong to the same course."
                )
        return value

    def validate(self, attrs):
        """Cycle check runs against the *instance*, so a module cannot be
        moved under one of its own descendants — the edit that silently
        amputates a subtree from the tree."""
        from django.core.exceptions import ValidationError as DjangoValidationError

        module = self.instance or CourseModule(**{
            "course_id": attrs.get("course").pk if attrs.get("course") else None,
        })
        parent = attrs.get("parent", module.parent)
        if parent is not None:
            if attrs.get("course") is not None and parent.course_id != attrs["course"].pk:
                raise serializers.ValidationError(
                    {"parent": "A parent module must belong to the same course."}
                )
            if module.would_create_cycle(parent):
                raise serializers.ValidationError(
                    {"parent": "Setting this parent would create a folder cycle."}
                )
            # Depth is unbounded, but a pre-existing corrupt chain must not be
            # extended silently.
            try:
                module.validate_parent(parent)
            except DjangoValidationError as exc:
                raise serializers.ValidationError(exc.messages)
        return attrs


class ContentItemSerializer(serializers.ModelSerializer):
    content_url = serializers.SerializerMethodField()
    content_text = serializers.SerializerMethodField()
    blocks = serializers.SerializerMethodField()
    learning_object_title = serializers.CharField(
        source="learning_object.title", read_only=True, default=None,
    )
    learning_object_version = serializers.IntegerField(
        source="learning_object.version", read_only=True, default=None,
    )
    # Instructor-only KC completion counts, keyed by block id (C14).
    knowledge_check_stats = serializers.SerializerMethodField()

    class Meta:
        model = ContentItem
        fields = [
            "id", "module", "title", "content_type", "content_url",
            "content_text", "order", "duration_minutes",
            "is_published", "release_at", "hide_at", "is_formative",
            "body", "video_url", "external_url", "document",
            "source_provider", "source_mime_type",
            "activity_reference", "blocks",
            "learning_object", "learning_object_title",
            "learning_object_version", "source_collection_file",
            "knowledge_check_stats",
            "created_at", "updated_at",
        ]
        read_only_fields = ["id", "created_at", "updated_at"]

    def validate_body(self, value):
        from academic.services.html_sanitize import sanitize_html

        return sanitize_html(value or "")

    def validate_document(self, upload):
        # Per-file quota (P3 H10); the per-course check needs the module,
        # so it runs in validate() below.
        from core_platform.quotas import QuotaExceeded, validate_upload_size

        if upload:
            try:
                validate_upload_size(upload)
            except QuotaExceeded as exc:
                raise serializers.ValidationError(str(exc))
        return upload

    def validate(self, attrs):
        upload = attrs.get("document")
        module = attrs.get("module") or getattr(self.instance, "module", None)
        if upload and module is not None:
            from core_platform.quotas import QuotaExceeded
            from academic.services.storage_quota import check_course_quota

            replacing = 0
            if self.instance is not None and self.instance.document:
                try:
                    replacing = self.instance.document.size or 0
                except Exception:
                    replacing = 0
            try:
                check_course_quota(
                    module.course, upload.size or 0,
                    replacing_bytes=replacing,
                )
            except QuotaExceeded as exc:
                raise serializers.ValidationError({"document": str(exc)})
        return attrs

    def get_blocks(self, obj):
        """Own blocks, or — for an LOR-linked item with none of its own — the
        learning object's current blocks, so repository edits reflect live."""
        own = list(obj.blocks.all())
        if own:
            return ContentBlockSerializer(
                own, many=True, context=self.context,
            ).data
        if obj.learning_object_id and obj.learning_object.blocks:
            staff = _viewer_is_course_staff(self.context, obj.module.course_id)
            rendered = []
            for index, entry in enumerate(obj.learning_object.blocks):
                content = entry.get("content_json") or {}
                if entry.get("block_type") == "knowledge-check" and not staff:
                    content = strip_kc_answers(content)
                rendered.append({
                    "id": None,
                    "content_item": obj.id,
                    "block_type": entry.get("block_type"),
                    "order": index,
                    "content_json": content,
                    "created_at": None,
                    "updated_at": None,
                })
            return rendered
        return []

    def get_knowledge_check_stats(self, obj):
        kc_blocks = [b for b in obj.blocks.all()
                     if b.block_type == "knowledge-check"]
        if not kc_blocks:
            return None
        if not _viewer_is_course_staff(self.context, obj.module.course_id):
            return None
        from academic.models.course import KnowledgeCheckAttempt

        stats = {}
        for block in kc_blocks:
            attempts = KnowledgeCheckAttempt.objects.filter(block=block)
            stats[str(block.id)] = {
                "attempts": attempts.count(),
                "students_attempted": attempts.values("user").distinct().count(),
                "students_completed": attempts.filter(completed=True)
                .values("user").distinct().count(),
            }
        return stats

    def get_content_url(self, obj):
        if obj.content_type == "video_embed" or obj.content_type == "video_link":
            return obj.video_url or ""
        if obj.content_type == "link":
            return obj.external_url or ""
        if obj.content_type == "document" and obj.document:
            try:
                return obj.document.url
            except Exception:
                return ""
        if obj.learning_object_id:
            if obj.learning_object.external_url:
                return obj.learning_object.external_url
            if obj.learning_object.file:
                try:
                    return obj.learning_object.file.url
                except Exception:
                    return ""
        return ""

    def get_content_text(self, obj):
        if obj.learning_object_id and not obj.body:
            return obj.learning_object.body or ""
        if obj.content_type in ("rich_text", "document", "activity",
                                "ultra_document"):
            return obj.body or ""
        return ""


class CourseVersionSerializer(serializers.ModelSerializer):
    changed_by_name = serializers.CharField(
        source="created_by.get_full_name", read_only=True,
    )

    class Meta:
        model = CourseVersion
        fields = [
            "id", "course", "version_number", "state", "review_notes",
            "snapshot", "created_by", "changed_by_name",
            "published_at", "archived_at", "created_at",
        ]
        read_only_fields = ["id", "created_at"]
