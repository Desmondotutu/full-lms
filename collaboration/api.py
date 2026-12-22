"""
Conversations, notification preferences and agent tools (Phase 4 Sprint 19).

The viewsets stay thin: every access decision is a question
:mod:`collaboration.conversations` already answers, and re-asking it here is
how an endpoint ends up with a slightly different rule than its sibling.
What the views *do* own is the mapping from a refusal to an HTTP answer —
a locked conversation is 409, a conversation you cannot read is 403, and a
malformed body is 400. Those three are distinct and a client needs to tell
them apart.
"""

from __future__ import annotations

import logging

from django.core.exceptions import ValidationError
from django.db.models import Q
from django.utils import timezone
from rest_framework import serializers, status, viewsets
from rest_framework.exceptions import ValidationError as DRFValidationError
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from collaboration import agent_tools
from collaboration.conversations import (
    can_grade,
    can_moderate,
    can_post,
    can_read,
    configure_grading,
    create_conversation,
    create_post,
    get_or_create_class_conversation,
    grade_participant,
    grading_participants,
    own_grade,
    delete_post,
    restore_revision,
    revision_history,
    set_archived,
    set_locked,
    visible_conversations,
)
from collaboration.models import (
    Conversation,
    ConversationGrade,
    ConversationParticipant,
    NotificationPreference,
    Post,
    PushDevice,
)
from collaboration.permissions import (
    FLAG_AGENT_TOOLS,
    FLAG_CONVERSATIONS,
    FLAG_PUSH,
    FlagEnabled,
)
from collaboration.serializers import (
    ConversationCreateSerializer,
    ConversationSerializer,
    NotificationPreferenceSerializer,
    ParticipantSerializer,
    PostCreateSerializer,
    PostSerializer,
    PushDeviceSerializer,
    WikiRevisionSerializer,
)

logger = logging.getLogger(__name__)


# ── Graded discussions/journals (P1) ────────────────────────────────────────
#
# The grading serializers live here, subclassing the Sprint 19 ones, so
# the conversation payload gains points/group/own-grade without a second
# definition of the base shape. ``my_grade`` is the caller's own row
# only — a student never receives another student's grade or feedback
# in any payload this viewset returns, group journal included.



class ConversationGradeSerializer(serializers.ModelSerializer):
    graded_by_name = serializers.SerializerMethodField()

    class Meta:
        model = ConversationGrade
        fields = [
            "id", "student", "score", "feedback", "graded_by",
            "graded_by_name", "graded_at", "score_entry",
        ]
        read_only_fields = fields

    def get_graded_by_name(self, obj):
        if not obj.graded_by_id:
            return None
        return obj.graded_by.get_full_name() or obj.graded_by.email


class GradedConversationSerializer(ConversationSerializer):
    group_name = serializers.SerializerMethodField()
    is_graded = serializers.BooleanField(read_only=True)
    can_grade = serializers.SerializerMethodField()
    my_grade = serializers.SerializerMethodField()

    class Meta(ConversationSerializer.Meta):
        fields = ConversationSerializer.Meta.fields + [
            "points_possible", "grade_weight", "grade_component",
            "group", "group_name", "is_graded", "can_grade", "my_grade",
        ]
        read_only_fields = ConversationSerializer.Meta.read_only_fields + [
            "points_possible", "grade_weight", "grade_component",
            "group", "group_name", "is_graded", "can_grade", "my_grade",
        ]

    def get_group_name(self, obj):
        return obj.group.name if obj.group_id else None

    def get_can_grade(self, obj):
        request = self.context.get("request")
        return bool(request) and can_grade(request.user, obj)

    def get_my_grade(self, obj):
        request = self.context.get("request")
        if not request or not obj.is_graded:
            return None
        # Prefetched by the viewset (caller's rows only); fall back to a
        # query for single-object paths that did not prefetch.
        prefetched = getattr(obj, "my_grades", None)
        grade = prefetched[0] if prefetched else (
            None if prefetched is not None else own_grade(request.user, obj)
        )
        if grade is None:
            return None
        return ConversationGradeSerializer(grade).data


class GradedConversationCreateSerializer(ConversationCreateSerializer):
    # Null/absent points = ungraded. The engine enforces staff-only,
    # kind, group and offering rules; shape only here.
    points_possible = serializers.DecimalField(
        max_digits=7, decimal_places=2, required=False, allow_null=True,
    )
    grade_weight = serializers.DecimalField(
        max_digits=5, decimal_places=2, required=False, allow_null=True,
    )
    group_id = serializers.IntegerField(required=False, allow_null=True)
    journal_owner_id = serializers.IntegerField(
        required=False, allow_null=True,
    )


class GradeParticipantSerializer(serializers.Serializer):
    student_id = serializers.IntegerField()
    score = serializers.DecimalField(
        max_digits=7, decimal_places=2, required=False, allow_null=True,
        default=None,
    )
    feedback = serializers.CharField(
        required=False, allow_blank=True, default="",
    )


class ConfigureGradingSerializer(serializers.Serializer):
    points_possible = serializers.DecimalField(
        max_digits=7, decimal_places=2, required=False, allow_null=True,
        default=None,
    )
    grade_weight = serializers.DecimalField(
        max_digits=5, decimal_places=2, required=False, allow_null=True,
        default=None,
    )


def _participant_row(row):
    """One instructor grading-list row (staff payload only)."""
    student = row["student"]
    grade = row["grade"]
    return {
        "student_id": student.id,
        "student_name": student.get_full_name() or student.email,
        "post_count": row["post_count"],
        "last_post_at": row["last_post_at"],
        "grade": (
            ConversationGradeSerializer(grade).data if grade else None
        ),
    }


def _refusal(exc: ValidationError):
    """ValidationError → 400 with the messages, as Sprint 16/17/18 do."""
    return Response({"detail": "; ".join(exc.messages)},
                    status=status.HTTP_400_BAD_REQUEST)


class ConversationViewSet(viewsets.ModelViewSet):
    """
    ``/api/collaboration/conversations/`` — discussions, journals, blogs, wikis.

    The queryset is the caller's visible set (``visible_conversations``), so
    an unfiltered list cannot leak a conversation the caller may not read —
    including a student else's journal, which is the failure this app is most
    capable of.
    """

    serializer_class = GradedConversationSerializer
    permission_classes = [IsAuthenticated, FlagEnabled]
    required_flag = FLAG_CONVERSATIONS
    http_method_names = ["get", "post", "head", "options"]

    #: Query parameters the list honours.
    #:
    #: ``kind`` — the Conversations page has filtered by it since Sprint 19.
    #: The viewset had no filter backends at all, so the parameter was read by
    #: the client, sent, and silently ignored: every chip returned every kind.
    #:
    #: ``course_offering`` — the course view's Discussions tab asks for one
    #: course's threads. It matches the conversation's *home* offering and any
    #: offering it is shared into, because a thread pulled into this course is
    #: part of this course's discussions.
    FILTER_PARAMS = ("kind", "course_offering", "visibility", "is_archived")

    def get_queryset(self):
        from django.db.models import Prefetch

        qs = visible_conversations(self.request.user).select_related(
            "course_offering__course", "author", "group",
        ).prefetch_related(Prefetch(
            # The caller's own grade rows only — ``my_grade`` must never
            # become a window into a classmate's mark.
            "grades",
            queryset=ConversationGrade.objects.filter(
                student=self.request.user,
            ).select_related("graded_by"),
            to_attr="my_grades",
        ))
        params = self.request.query_params

        kind = (params.get("kind") or "").strip()
        if kind:
            valid = dict(Conversation.Kind.choices)
            if kind not in valid:
                # A filter that matches nothing is not the same as a filter
                # that cannot match; the caller gets told which kinds exist.
                raise DRFValidationError(
                    {"detail": f"Unknown kind {kind!r}.",
                     "valid": sorted(valid)}
                )
            qs = qs.filter(kind=kind)

        offering = (params.get("course_offering") or params.get("offering") or "").strip()
        if offering:
            try:
                offering_id = int(offering)
            except (TypeError, ValueError):
                raise DRFValidationError(
                    {"detail": f"course_offering={offering!r} is not an id."}
                )
            qs = qs.filter(
                Q(course_offering_id=offering_id)
                | Q(share_rows__offering_id=offering_id)
            ).distinct()

        visibility = (params.get("visibility") or "").strip()
        if visibility:
            valid = dict(Conversation.Visibility.choices)
            if visibility not in valid:
                raise DRFValidationError(
                    {"detail": f"Unknown visibility {visibility!r}.",
                     "valid": sorted(valid)}
                )
            qs = qs.filter(visibility=visibility)

        archived = params.get("is_archived")
        if archived is not None:
            wanted = archived.lower() not in ("0", "false", "no")
            qs = qs.filter(is_archived=wanted)

        return qs

    def get_serializer_context(self):
        ctx = super().get_serializer_context()
        ctx["request"] = self.request
        return ctx

    def create(self, request, *args, **kwargs):
        payload = GradedConversationCreateSerializer(data=request.data)
        payload.is_valid(raise_exception=True)
        data = payload.validated_data

        offering = None
        if data.get("course_offering"):
            from academic.models.course import CourseOffering

            offering = CourseOffering.objects.filter(
                pk=data["course_offering"]).first()
            if offering is None:
                return Response({"detail": "No such course offering."},
                                status=status.HTTP_404_NOT_FOUND)

        content_item = None
        if data.get("content_item_id"):
            from academic.models.course import ContentItem

            content_item = ContentItem.objects.filter(
                pk=data["content_item_id"]).first()
            if content_item is None:
                return Response({"detail": "No such content item."},
                                status=status.HTTP_404_NOT_FOUND)

        assignment = None
        if data.get("assignment_id"):
            from academic.models import Assignment

            assignment = Assignment.objects.filter(
                pk=data["assignment_id"]).first()
            if assignment is None:
                return Response({"detail": "No such assignment."},
                                status=status.HTTP_404_NOT_FOUND)

        assessment = None
        if data.get("assessment_id"):
            from assessment.models import Assessment

            assessment = Assessment.objects.filter(
                pk=data["assessment_id"]).first()
            if assessment is None:
                return Response({"detail": "No such assessment."},
                                status=status.HTTP_404_NOT_FOUND)

        group = None
        if data.get("group_id"):
            from academic.models.course_groups import CourseGroup

            group = CourseGroup.objects.select_related("group_set").filter(
                pk=data["group_id"]).first()
            if group is None:
                return Response({"detail": "No such course group."},
                                status=status.HTTP_404_NOT_FOUND)

        journal_owner = None
        if data.get("journal_owner_id"):
            from accounts.models import CustomUser

            journal_owner = CustomUser.objects.filter(
                pk=data["journal_owner_id"]).first()
            if journal_owner is None:
                return Response({"detail": "No such journal owner."},
                                status=status.HTTP_404_NOT_FOUND)

        try:
            conversation = create_conversation(
                actor=request.user,
                kind=data["kind"],
                title=data["title"],
                description=data.get("description", ""),
                course_offering=offering,
                tenant_wide=data.get("tenant_wide", False),
                visibility=data.get("visibility", Conversation.Visibility.COURSE),
                participant_ids=data.get("participant_ids") or [],
                shared_offering_ids=data.get("shared_offering_ids") or [],
                content_item=content_item,
                assignment=assignment,
                assessment=assessment,
                points_possible=data.get("points_possible"),
                grade_weight=data.get("grade_weight"),
                group=group,
                journal_owner=journal_owner,
            )
        except ValidationError as exc:
            return Response({"detail": "; ".join(exc.messages)},
                            status=status.HTTP_403_FORBIDDEN)

        serializer = self.get_serializer(conversation)
        return Response(serializer.data, status=status.HTTP_201_CREATED)

    # ── class conversations on assignments/tests (P0c) ─────────────────────

    @action(detail=False, methods=["post"], url_path="for_assignment")
    def for_assignment(self, request):
        """POST {assignment_id} → the assignment's thread (get-or-create)."""
        from academic.models import Assignment

        return self._for_anchor(request, Assignment, "assignment_id", "assignment")

    @action(detail=False, methods=["post"], url_path="for_assessment")
    def for_assessment(self, request):
        """POST {assessment_id} → the test's thread (get-or-create)."""
        from assessment.models import Assessment

        return self._for_anchor(request, Assessment, "assessment_id", "assessment")

    def _for_anchor(self, request, model, id_field, anchor_field):
        anchor_id = request.data.get(id_field)
        if anchor_id is None:
            return Response({"detail": f"{id_field} is required."},
                            status=status.HTTP_400_BAD_REQUEST)
        try:
            anchor_id = int(anchor_id)
        except (TypeError, ValueError):
            return Response({"detail": f"{id_field} must be an id."},
                            status=status.HTTP_400_BAD_REQUEST)
        target = model.objects.filter(pk=anchor_id).first()
        if target is None:
            return Response({"detail": f"No such {anchor_field}."},
                            status=status.HTTP_404_NOT_FOUND)
        try:
            conversation, created = get_or_create_class_conversation(
                actor=request.user, **{anchor_field: target},
            )
        except ValidationError as exc:
            # Toggle off / anonymous grading / not enrolled: a refusal the
            # panel renders as "not available", not a malformed request.
            return Response({"detail": "; ".join(exc.messages)},
                            status=status.HTTP_403_FORBIDDEN)
        return Response(
            self.get_serializer(conversation).data,
            status=status.HTTP_201_CREATED if created else status.HTTP_200_OK,
        )

    # ── posts ───────────────────────────────────────────────────────────────

    @action(detail=True, methods=["get", "post"])
    def posts(self, request, pk=None):
        conversation = self.get_object()

        if request.method == "GET":
            qs = conversation.posts.select_related(
                "author", "conversation").prefetch_related("mentions__user")
            if not can_moderate(request.user, conversation):
                # Moderators need the deleted rows to understand the thread;
                # everyone else sees them as absent, not as errors.
                qs = qs.filter(is_deleted=False)
            return Response(PostSerializer(qs, many=True, context={"request": request}).data)

        payload = PostCreateSerializer(data=request.data)
        payload.is_valid(raise_exception=True)
        data = payload.validated_data

        parent = None
        if data.get("parent"):
            parent = Post.objects.filter(pk=data["parent"]).first()
            if parent is None or parent.conversation_id != conversation.pk:
                return Response(
                    {"detail": "That parent post is not in this conversation."},
                    status=status.HTTP_400_BAD_REQUEST,
                )

        try:
            post = create_post(
                conversation=conversation, author=request.user,
                body=data["body"], parent=parent, request=request,
            )
        except ValidationError as exc:
            # A locked conversation is a conflict, not a bad request: the body
            # was fine and retrying it unchanged will not help.
            code = status.HTTP_409_CONFLICT if conversation.is_locked or conversation.is_archived else status.HTTP_400_BAD_REQUEST
            return Response({"detail": "; ".join(exc.messages)}, status=code)

        return Response(
            PostSerializer(post, context={"request": request}).data,
            status=status.HTTP_201_CREATED,
        )

    @action(detail=True, methods=["post"], url_path="lock")
    def lock(self, request, pk=None):
        return self._moderate(request, set_locked, locked=True)

    @action(detail=True, methods=["post"], url_path="unlock")
    def unlock(self, request, pk=None):
        return self._moderate(request, set_locked, locked=False)

    @action(detail=True, methods=["post"], url_path="archive")
    def archive(self, request, pk=None):
        return self._moderate(request, set_archived, archived=True)

    @action(detail=True, methods=["post"], url_path="unarchive")
    def unarchive(self, request, pk=None):
        return self._moderate(request, set_archived, archived=False)

    def _moderate(self, request, fn, **kwargs):
        conversation = self.get_object()
        try:
            updated = fn(conversation=conversation, actor=request.user, **kwargs)
        except ValidationError as exc:
            return Response({"detail": "; ".join(exc.messages)},
                            status=status.HTTP_403_FORBIDDEN)
        return Response(self.get_serializer(updated).data)

    # ── participants ────────────────────────────────────────────────────────

    @action(detail=True, methods=["get", "post", "delete"])
    def participants(self, request, pk=None):
        conversation = self.get_object()
        if not can_moderate(request.user, conversation):
            return Response({"detail": "You cannot manage participants."},
                            status=status.HTTP_403_FORBIDDEN)

        if request.method == "GET":
            rows = conversation.participant_rows.select_related("user")
            return Response(ParticipantSerializer(rows, many=True).data)

        if request.method == "DELETE":
            user_id = request.data.get("user")
            deleted, _ = ConversationParticipant.objects.filter(
                conversation=conversation, user_id=user_id,
            ).delete()
            return Response({"removed": bool(deleted)})

        user_ids = request.data.get("user_ids") or []
        created = []
        for uid in user_ids:
            row, _ = ConversationParticipant.objects.get_or_create(
                conversation=conversation, user_id=uid,
                defaults={"added_by": request.user},
            )
            created.append(row)
        return Response(
            ParticipantSerializer(created, many=True).data,
            status=status.HTTP_201_CREATED,
        )

    # ── grading (graded discussions/journals, P1) ───────────────────────────

    @action(detail=True, methods=["get"], url_path="grades")
    def grades(self, request, pk=None):
        """
        GET the grading state. Staff get the participant list with every
        grade; a student gets only their own grade (group-journal
        members included — posts are shared, marks are not).
        """
        conversation = self.get_object()
        payload = {
            "conversation": conversation.id,
            "kind": conversation.kind,
            "points_possible": (
                str(conversation.points_possible)
                if conversation.points_possible is not None else None
            ),
            "grade_weight": (
                str(conversation.grade_weight)
                if conversation.grade_weight is not None else None
            ),
            "grade_component": conversation.grade_component_id,
            "group": conversation.group_id,
            "group_name": (
                conversation.group.name if conversation.group_id else None
            ),
            "is_graded": conversation.is_graded,
            "can_grade": can_grade(request.user, conversation),
        }
        if payload["can_grade"]:
            payload["participants"] = [
                _participant_row(row)
                for row in grading_participants(conversation)
            ]
        else:
            grade = own_grade(request.user, conversation)
            payload["my_grade"] = (
                ConversationGradeSerializer(grade).data if grade else None
            )
        return Response(payload)

    @action(detail=True, methods=["post"], url_path="grade")
    def grade(self, request, pk=None):
        """POST {student_id, score, feedback} — grade one participant.

        ``score: null`` clears the mark and its gradebook entry.
        """
        conversation = self.get_object()
        if not can_grade(request.user, conversation):
            return Response(
                {"detail": "Only teaching staff can grade this conversation."},
                status=status.HTTP_403_FORBIDDEN,
            )
        payload = GradeParticipantSerializer(data=request.data)
        payload.is_valid(raise_exception=True)
        data = payload.validated_data

        from accounts.models import CustomUser

        student = CustomUser.objects.filter(pk=data["student_id"]).first()
        if student is None:
            return Response({"detail": "No such student."},
                            status=status.HTTP_404_NOT_FOUND)
        try:
            grade = grade_participant(
                conversation=conversation, actor=request.user,
                student=student, score=data.get("score"),
                feedback=data.get("feedback", ""),
            )
        except ValidationError as exc:
            return _refusal(exc)
        row = next(
            (r for r in grading_participants(conversation)
             if r["student"].id == student.id),
            {"student": student, "post_count": 0, "last_post_at": None,
             "grade": grade},
        )
        return Response({
            **_participant_row(row),
            "grade_component": conversation.grade_component_id,
        })

    @action(detail=True, methods=["post"], url_path="grading")
    def grading(self, request, pk=None):
        """POST {points_possible, grade_weight} — set/change/clear points.

        ``points_possible: null`` makes the conversation ungraded again
        and removes its gradebook column (grade/feedback rows are kept).
        """
        conversation = self.get_object()
        if not can_grade(request.user, conversation):
            return Response(
                {"detail": "Only teaching staff can set points on this conversation."},
                status=status.HTTP_403_FORBIDDEN,
            )
        payload = ConfigureGradingSerializer(data=request.data)
        payload.is_valid(raise_exception=True)
        try:
            updated = configure_grading(
                conversation=conversation, actor=request.user,
                points_possible=payload.validated_data.get("points_possible"),
                grade_weight=payload.validated_data.get("grade_weight"),
            )
        except ValidationError as exc:
            return _refusal(exc)
        return Response(self.get_serializer(updated).data)

    # ── wiki ────────────────────────────────────────────────────────────────

    @action(detail=True, methods=["get"], url_path="revisions")
    def revisions(self, request, pk=None):
        conversation = self.get_object()
        rows = revision_history(conversation)
        return Response(WikiRevisionSerializer(rows, many=True).data)

    @action(detail=True, methods=["post"], url_path="save-revision")
    def save_revision(self, request, pk=None):
        conversation = self.get_object()
        from collaboration.conversations import save_revision as _save

        try:
            revision = _save(
                conversation=conversation,
                user=request.user,
                title=request.data.get("title", ""),
                body=request.data.get("body", ""),
                summary=request.data.get("summary", ""),
                request=request,
            )
        except ValidationError as exc:
            code = status.HTTP_409_CONFLICT if conversation.is_locked else status.HTTP_400_BAD_REQUEST
            return Response({"detail": "; ".join(exc.messages)}, status=code)
        return Response(WikiRevisionSerializer(revision).data,
                        status=status.HTTP_201_CREATED)

    @action(detail=True, methods=["post"], url_path="restore-revision")
    def restore_revision(self, request, pk=None):
        conversation = self.get_object()
        number = request.data.get("number")
        if number is None:
            return Response({"detail": "number is required."},
                            status=status.HTTP_400_BAD_REQUEST)
        try:
            revision = restore_revision(
                conversation=conversation, user=request.user,
                number=int(number), request=request,
            )
        except (ValidationError, ValueError) as exc:
            messages = exc.messages if isinstance(exc, ValidationError) else [str(exc)]
            # A missing revision is 404; anything else here is a refusal, and
            # this is a moderation action like _moderate() and participants(),
            # so it answers 403 rather than telling the caller their request was
            # malformed.
            if "does not exist" in messages[0]:
                return Response({"detail": "; ".join(messages)},
                                status=status.HTTP_404_NOT_FOUND)
            return Response({"detail": "; ".join(messages)},
                            status=status.HTTP_403_FORBIDDEN)
        return Response(WikiRevisionSerializer(revision).data,
                        status=status.HTTP_201_CREATED)


class PostViewSet(viewsets.ReadOnlyModelViewSet):
    """
    ``/api/collaboration/posts/`` — read a post, or delete one's own.

    Scoped to the caller's visible conversations for the same reason the
    conversation list is: an unscoped ``/posts/<id>/`` would be a
    read-anything-by-id hole next to a correctly-scoped list.
    """

    serializer_class = PostSerializer
    permission_classes = [IsAuthenticated, FlagEnabled]
    required_flag = FLAG_CONVERSATIONS

    def get_queryset(self):
        visible = visible_conversations(self.request.user).values_list("id", flat=True)
        return (
            Post.objects.filter(conversation_id__in=visible)
            .select_related("author", "conversation")
            .prefetch_related("mentions__user")
        )

    @action(detail=True, methods=["post"])
    def delete(self, request, pk=None):
        post = self.get_object()
        try:
            deleted = delete_post(post=post, actor=request.user)
        except ValidationError as exc:
            return Response({"detail": "; ".join(exc.messages)},
                            status=status.HTTP_403_FORBIDDEN)
        return Response(PostSerializer(deleted, context={"request": request}).data)


# ── Notification preferences ────────────────────────────────────────────────

class NotificationPreferenceView(APIView):
    """
    ``GET  /api/collaboration/notification-preferences/``
        The whole category × channel matrix, defaults included.
    ``PUT``
        Upsert rows. A cell absent from the payload is untouched, so the UI
        can PATCH one channel without knowing the rest of the matrix.
    """

    permission_classes = [IsAuthenticated]
    http_method_names = ["get", "put", "patch", "head", "options"]

    def get(self, request):
        from collaboration.notify import effective_matrix

        return Response({
            "matrix": effective_matrix(request.user),
            "categories": [
                {"value": value, "label": label}
                for value, label in NotificationPreference.Category.choices
            ],
            "channels": list(NotificationPreference.CHANNELS),
        })

    def put(self, request):
        from core_platform.audit import AuditEventAction, AuditLogger

        rows = request.data.get("preferences")
        if not isinstance(rows, list):
            return Response({"detail": "preferences must be a list."},
                            status=status.HTTP_400_BAD_REQUEST)

        serializer = NotificationPreferenceSerializer(data=rows, many=True)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        written = []
        for entry in serializer.validated_data:
            row, _ = NotificationPreference.objects.update_or_create(
                user=request.user,
                category=entry["category"],
                channel=entry["channel"],
                defaults={
                    "is_enabled": entry.get("is_enabled", True),
                    "quiet_start": entry.get("quiet_start"),
                    "quiet_end": entry.get("quiet_end"),
                },
            )
            written.append(row)

        try:
            AuditLogger().log(
                actor=request.user,
                action=AuditEventAction.NOTIFICATION_PREFERENCE_UPDATED,
                target_type="notification_preference",
                target_id=request.user.pk,
                metadata={
                    "cells": [f"{r.category}/{r.channel}={r.is_enabled}" for r in written],
                },
                request=request,
            )
        except Exception:  # noqa: BLE001 - preference saved; audit must not 500
            logger.exception("Preference audit write failed")

        return Response(NotificationPreferenceSerializer(written, many=True).data)


# ── Push devices ────────────────────────────────────────────────────────────

class PushDeviceViewSet(viewsets.ViewSet):
    """
    ``/api/collaboration/push/devices/`` — the caller's own devices.

    Gated by ``notifications.push`` so a tenant that has not enabled the push
    channel cannot accumulate device rows, while a user who turns push *off*
    in their preferences keeps their device registered for when they turn it
    back on.
    """

    serializer_class = PushDeviceSerializer
    permission_classes = [IsAuthenticated, FlagEnabled]
    required_flag = FLAG_PUSH

    def list(self, request):
        rows = PushDevice.objects.filter(user=request.user)
        return Response(PushDeviceSerializer(rows, many=True).data)

    def create(self, request):
        from core_platform.audit import AuditEventAction, AuditLogger

        from collaboration.push import register_device

        try:
            device = register_device(
                user=request.user,
                token=request.data.get("token", ""),
                platform=request.data.get("platform", ""),
                app_version=request.data.get("app_version", ""),
            )
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        try:
            AuditLogger().log(
                actor=request.user,
                action=AuditEventAction.PUSH_DEVICE_REGISTERED,
                target_type="push_device",
                target_id=device.pk,
                metadata={"platform": device.platform},
                request=request,
            )
        except Exception:  # noqa: BLE001
            logger.exception("Push device audit write failed")

        return Response(PushDeviceSerializer(device).data,
                        status=status.HTTP_201_CREATED)

    def destroy(self, request, pk=None):
        from collaboration.push import deactivate_device

        device = PushDevice.objects.filter(pk=pk, user=request.user).first()
        if device is None:
            return Response({"detail": "No such device."},
                            status=status.HTTP_404_NOT_FOUND)
        deactivate_device(user=request.user, token=device.token)
        return Response(status=status.HTTP_204_NO_CONTENT)


# ── Agent tools (MCP surface) ───────────────────────────────────────────────

class AgentToolView(APIView):
    """
    ``GET /api/collaboration/agent-tools/`` — ``tools/list`` for this user.

    ``POST`` with ``{"name": ..., "arguments": {...}}`` invokes a tool as the
    caller. The tool registry (Sprint 21 will wrap this in an MCP server) does
    the gating, so there is no second list to keep in step.
    """

    permission_classes = [IsAuthenticated, FlagEnabled]
    required_flag = FLAG_AGENT_TOOLS
    http_method_names = ["get", "post", "head", "options"]

    def get(self, request):
        return Response({
            "flag": FLAG_AGENT_TOOLS,
            "tools": agent_tools.describe(request.user,
                                          tenant=getattr(request, "tenant", None)),
        })

    def post(self, request):
        name = request.data.get("name")
        if not name:
            return Response({"detail": "name is required."},
                            status=status.HTTP_400_BAD_REQUEST)
        try:
            result = agent_tools.call(
                name,
                user=request.user,
                arguments=request.data.get("arguments") or {},
                tenant=getattr(request, "tenant", None),
            )
        except agent_tools.ToolRefused as exc:
            return Response(
                {"detail": str(exc), "code": exc.code},
                status=getattr(exc, "status", status.HTTP_403_FORBIDDEN),
            )
        return Response({"name": name, "result": result})