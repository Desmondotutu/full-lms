"""
Serializers for the simulator fleet (Phase 3, Sprint 15).

DRF never calls ``Model.clean()``, so every invariant the models state is
mirrored in ``validate()`` (the pattern this project has used since Sprint 7):

* a simulator delivers a **simulator-only** type, or it is a typo waiting to
  produce simulator hours against an aircraft;
* a retired unit cannot also be active;
* a completed maintenance record carries a completion time, and only one does;
* the next check cannot fall due before the current one.

The read-only payloads (``SimulatorBoardSerializer``, ``SimulatorSessionLog``)
are shaped for the dashboard rather than for the table: the live state is
derived server-side because a stored status goes stale the moment the
timetable moves.
"""

from __future__ import annotations

from rest_framework import serializers

from aviation.simulator_models import Simulator, SimulatorMaintenance


class SimulatorSerializer(serializers.ModelSerializer):
    """The registry row. Writes need ``schedule.manage``."""

    aircraft_type_code = serializers.CharField(
        source="aircraft_type.code",
        read_only=True,
    )
    qualification_level_display = serializers.CharField(
        source="get_qualification_level_display",
        read_only=True,
    )
    status_display = serializers.CharField(
        source="get_status_display",
        read_only=True,
    )

    class Meta:
        model = Simulator
        fields = [
            "id",
            "institution",
            "code",
            "name",
            "aircraft_type",
            "aircraft_type_code",
            "manufacturer",
            "model",
            "serial_number",
            "qualification_level",
            "qualification_level_display",
            "location",
            "status",
            "status_display",
            "notes",
            "is_active",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["id", "institution", "created_at", "updated_at"]

    def validate_aircraft_type(self, value):
        if not value.simulator_only:
            raise serializers.ValidationError(
                f"{value.code} is not a simulator-only type. A simulator "
                "delivers a type that cannot fly."
            )
        return value

    def validate(self, attrs):
        status = attrs.get("status") or getattr(self.instance, "status", "available")
        is_active = attrs.get(
            "is_active",
            getattr(self.instance, "is_active", True),
        )
        if status == "retired" and is_active:
            raise serializers.ValidationError(
                {"is_active": "A retired simulator cannot also be active."}
            )
        self._validate_unique_code(attrs)
        return attrs

    def _validate_unique_code(self, attrs):
        """
        The unit code is the booking's tail number, so it must be unique.

        Checked here rather than left to the database constraint: DRF does
        not map a ``UniqueConstraint`` to a field error, so a duplicate code
        would surface as a 500 from the write path.
        """
        code = attrs.get("code") or getattr(self.instance, "code", None)
        if not code:
            return
        aircraft_type = attrs.get("aircraft_type") or getattr(
            self.instance,
            "aircraft_type",
            None,
        )
        institution = getattr(aircraft_type, "institution", None)
        if institution is None:
            return
        clash = Simulator.objects.filter(
            institution=institution,
            code__iexact=code,
        ).exclude(pk=getattr(self.instance, "pk", None))
        if clash.exists():
            raise serializers.ValidationError(
                {"code": f"{code} is already registered at this campus."}
            )


class SimulatorMaintenanceSerializer(serializers.ModelSerializer):
    """One inspection, calibration, repair or qualification check."""

    kind_display = serializers.CharField(
        source="get_kind_display",
        read_only=True,
    )
    status_display = serializers.CharField(
        source="get_status_display",
        read_only=True,
    )
    simulator_code = serializers.CharField(
        source="simulator.code",
        read_only=True,
    )
    performed_by_name = serializers.SerializerMethodField()
    is_open = serializers.SerializerMethodField()
    is_out_of_service = serializers.BooleanField(
        source="blocks_booking",
        read_only=True,
    )

    class Meta:
        model = SimulatorMaintenance
        fields = [
            "id",
            "simulator",
            "simulator_code",
            "kind",
            "kind_display",
            "status",
            "status_display",
            "scheduled_for",
            "completed_at",
            "next_due",
            "duration_minutes",
            "reference",
            "performed_by",
            "performed_by_name",
            "notes",
            "is_open",
            "is_out_of_service",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["id", "created_at", "updated_at"]

    def get_is_open(self, obj) -> bool:
        """Not closed yet — scheduled or in progress.

        Distinct from ``is_out_of_service``: a calibration booked for next
        week is open work, not an outage today.
        """
        return obj.status in ("scheduled", "in_progress")

    def get_performed_by_name(self, obj) -> str:
        if not obj.performed_by_id:
            return ""
        return obj.performed_by.get_full_name() or obj.performed_by.email

    def validate(self, attrs):
        status = attrs.get("status") or getattr(self.instance, "status", "scheduled")
        completed = attrs.get(
            "completed_at",
            getattr(self.instance, "completed_at", None),
        )
        if status == "completed" and not completed:
            raise serializers.ValidationError(
                {"completed_at": "A completed record needs a completion time."}
            )
        if completed and status != "completed":
            raise serializers.ValidationError(
                {"status": "Only a completed record carries a completion time."}
            )
        scheduled = attrs.get(
            "scheduled_for",
            getattr(self.instance, "scheduled_for", None),
        )
        next_due = attrs.get("next_due", getattr(self.instance, "next_due", None))
        if scheduled and next_due and next_due < scheduled:
            raise serializers.ValidationError(
                {"next_due": "The next check cannot fall due before this one."}
            )
        return attrs


class SimulatorBookingRequestSerializer(serializers.Serializer):
    """
    The write path for booking a unit.

    The unit comes from the URL (``/simulators/{id}/book/``) and the type
    from the unit, so neither is repeated in the body — one source of truth
    for what is being booked.
    """

    student = serializers.IntegerField(required=False, allow_null=True)
    instructor = serializers.IntegerField(required=False, allow_null=True)
    stage = serializers.IntegerField(required=False, allow_null=True)
    start_at = serializers.DateTimeField()
    end_at = serializers.DateTimeField()
    purpose = serializers.CharField(required=False, allow_blank=True, default="")
    notes = serializers.CharField(required=False, allow_blank=True, default="")

    def validate(self, attrs):
        if attrs["end_at"] <= attrs["start_at"]:
            raise serializers.ValidationError({"end_at": "A session must end after it starts."})
        if attrs.get("student") is None and attrs.get("instructor") is None:
            raise serializers.ValidationError(
                "A simulator session needs a student or an instructor — a "
                "slot nobody attends is not a schedule."
            )
        return attrs


class SimulatorSessionLogSerializer(serializers.Serializer):
    """
    Logging a delivered session.

    ``duration_minutes`` defaults to the booked slot, because the common
    case is that the session ran as scheduled and nobody should retype it.
    """

    duration_minutes = serializers.IntegerField(required=False, min_value=1)
    scenario = serializers.CharField(required=False, allow_blank=True, default="")
    remarks = serializers.CharField(required=False, allow_blank=True, default="")
    role = serializers.ChoiceField(
        choices=["dual", "pic", "instruction", "other"],
        default="dual",
    )


class SimulatorBoardRowSerializer(serializers.Serializer):
    """Read-only: one row of the usage dashboard."""

    id = serializers.IntegerField()
    code = serializers.CharField()
    name = serializers.CharField()
    aircraft_type = serializers.IntegerField()
    aircraft_type_code = serializers.CharField()
    qualification_level = serializers.CharField()
    qualification_level_display = serializers.CharField()
    location = serializers.CharField()
    status = serializers.CharField()
    label = serializers.CharField()
    detail = serializers.CharField()
    until = serializers.DateTimeField(allow_null=True, required=False)
    is_active = serializers.BooleanField()
    next_booking = serializers.DictField(allow_null=True, required=False)
    next_due = serializers.DateTimeField(allow_null=True, required=False)
    open_maintenance = serializers.IntegerField()


class SimulatorSessionSerializer(serializers.ModelSerializer):
    """A logged session and the training-record row it produced."""

    simulator_code = serializers.CharField(source="simulator.code", read_only=True)
    # ``log_entry_id``: the FK attribute is the *row*, and an IntegerField
    # would try to int() it.
    log_entry = serializers.IntegerField(source="log_entry_id", read_only=True)
    duration_minutes = serializers.IntegerField(read_only=True)
    date = serializers.DateField(read_only=True)
    # The delivered window. The record's ``date`` alone loses the time, and a
    # timetable row needs it.
    start_at = serializers.DateTimeField(source="booking.start_at", read_only=True)
    end_at = serializers.DateTimeField(source="booking.end_at", read_only=True)
    scenario = serializers.CharField(source="log_entry.scenario", read_only=True)
    student_name = serializers.SerializerMethodField()
    instructor_name = serializers.SerializerMethodField()

    class Meta:
        from aviation.simulator_models import SimulatorSession

        model = SimulatorSession
        fields = [
            "id",
            "booking",
            "simulator",
            "simulator_code",
            "log_entry",
            "date",
            "start_at",
            "end_at",
            "duration_minutes",
            "scenario",
            "student_name",
            "instructor_name",
            "logged_by",
            "logged_at",
        ]
        read_only_fields = fields

    def get_student_name(self, obj) -> str:
        student = obj.booking.student
        if student is None:
            return ""
        return student.get_full_name() or student.email

    def get_instructor_name(self, obj) -> str:
        instructor = obj.booking.instructor
        if instructor is None:
            return ""
        return instructor.get_full_name() or instructor.email


class MaintenanceCompletionSerializer(serializers.Serializer):
    """``complete`` on a maintenance record: close it, optionally re-arm it."""

    completed_at = serializers.DateTimeField(required=False)
    next_due = serializers.DateTimeField(required=False, allow_null=True)
    duration_minutes = serializers.IntegerField(required=False, min_value=0)
    reference = serializers.CharField(required=False, allow_blank=True)
    notes = serializers.CharField(required=False, allow_blank=True, default="")
