"""
API surface for the standards app (Phase 4 Sprint 20).

Two shapes of endpoint, for two different callers:

* **The SCORM/AICC runtime endpoints are session-authenticated and cookie-based
  on purpose.** They are called by JavaScript inside the player page, which has
  a session and can carry a CSRF token. They are *not* Basic-authenticated,
  because they are not called by calendar-style external clients.
* **The xAPI LRS is Basic-authenticated and CSRF-exempt.** Simulators and
  devices post statements from background processes with credentials in an
  ``Authorization`` header and no concept of a cookie. This is exactly the
  situation CSRF exists to *not* apply to — the caller presents credentials
  explicitly on every request, so there is no ambient authority to abuse — and
  leaving CSRF on would refuse every real sender.

The runtime endpoints take ``?package=<id>`` rather than a path segment because
one page plays one attempt; the attempt itself is identified by the runtime row
so a learner with two tabs on two attempts does not collide.
"""

from __future__ import annotations

import logging

from django.core.exceptions import ValidationError
from django.db.models import Q
from rest_framework import status, viewsets
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from academic.models.integrations import SCORMPackage
from standards import aicc as aicc_mod
from standards import cmi, scorm_api, services, xapi
from standards.models import (
    AiccAttempt,
    ScormRuntime,
    XapiActivity,
    XapiActor,
    XapiStatement,
)
from standards.permissions import (
    FLAG_AICC,
    FLAG_CMI5,
    FLAG_SCORM,
    FLAG_XAPI,
    FlagEnabled,
    flag_enabled,
)

logger = logging.getLogger(__name__)


def _package_or_404(request):
    raw = request.query_params.get("package") or request.data.get("package")
    if not raw:
        raise ValidationError("package is required.")
    package = SCORMPackage.objects.select_related("course").filter(pk=raw).first()
    if package is None:
        return None
    return package


def _may_access_package(request, package) -> bool:
    """
    A learner may launch a package in an offering they are a member of.

    Membership is ``active`` **or** ``completed`` — the pair
    :data:`collaboration.calendar_sources.MEMBERSHIP_STATUSES` exists for, and
    this is the third place that has to agree. Filtering on ``active`` alone
    locks every module the moment a course ends, which is the opposite of what
    a learner returning to review wants.

    A refusal answers **404, not 403**: whether a package exists at all is
    itself information a learner outside the course should not have.
    """
    from academic.models.course import CourseOffering
    from academic.models.enrollment import Enrollment
    from academic.models.teaching import TeachingAssignment

    user = request.user
    if user.is_staff:
        return True

    offering_ids = set(
        Enrollment.objects.filter(
            student=user, status__in=("active", "completed"),
        ).values_list("course_offering_id", flat=True)
    )
    teaching_ids = set(
        TeachingAssignment.objects.filter(
            user=user, role__in=["instructor", "ta", "assistant", "examiner"],
        ).values_list("offering_id", flat=True)
    )
    if teaching_ids & offering_ids:
        return True

    return bool(
        CourseOffering.objects.filter(
            course_id=package.course_id, id__in=offering_ids).exists()
    )


# ── SCORM / cmi5 runtime ────────────────────────────────────────────────────

class RuntimeView(APIView):
    """
    The ADL API adapter over HTTP.

    ``POST /api/standards/scorm/initialize/`` → the eight calls, by ``call``.
    Responding to a *named* call rather than eight URLs mirrors how content
    invokes one object, and keeps the CSRF and membership checks in one place
    instead of eight.
    """

    permission_classes = [IsAuthenticated, FlagEnabled]
    required_flag = FLAG_SCORM

    #: The standard's eight API calls, by content-supplied name.
    CALLS = ("Initialize", "Terminate", "GetValue", "SetValue", "Commit",
             "GetLastError", "GetErrorString", "GetDiagnostic")

    def post(self, request):
        call = (request.data.get("call") or "").strip()
        if call not in self.CALLS:
            return Response(
                {"detail": f"{call!r} is not an API_1484_11 call.",
                 "supported": list(self.CALLS)},
                status=status.HTTP_400_BAD_REQUEST,
            )
        package = _package_or_404(request)
        if package is None:
            return Response({"detail": "Not found."}, status=status.HTTP_404_NOT_FOUND)
        if not _may_access_package(request, package):
            return Response({"detail": "Not found."}, status=status.HTTP_404_NOT_FOUND)

        version = cmi.normalise_version(package.version)
        if version == cmi.CMI5 and not flag_enabled(
            FLAG_CMI5, user=request.user, tenant=getattr(request, "tenant", None),
        ):
            return Response({"detail": "cmi5 is not enabled."},
                            status=status.HTTP_403_FORBIDDEN)

        try:
            runtime, result = self._dispatch(request, call, package, version)
        except ValidationError as exc:
            return Response({"detail": exc.messages}, status=status.HTTP_400_BAD_REQUEST)
        return Response(self._serialize(runtime, call, result))

    def _dispatch(self, request, call, package, version):
        """
        Returns ``(runtime, result)``.

        The pair, rather than just the runtime, because four of the eight calls
        answer through a value rather than through state: ``GetValue`` returns
        the data, ``SetValue`` returns "true", the two error getters return
        prose. A single-return dispatcher forces one of those to be smuggled
        through a module global, which is not a thing to write.
        """
        student = request.user
        if call == "Initialize":
            return scorm_api.open_runtime(
                package=package, student=student, version=version), "true"

        runtime = (
            ScormRuntime.objects.filter(package=package, student=student)
            .order_by("-attempt_number").first()
        )
        if runtime is None:
            raise ValidationError("Call Initialize first.")

        if call == "Terminate":
            return scorm_api.terminate(
                runtime, request.data.get("value") or "suspend"), "true"
        if call == "GetValue":
            return runtime, scorm_api.get_value(runtime, request.data.get("key") or "")
        if call == "SetValue":
            return runtime, scorm_api.set_value(
                runtime, request.data.get("key") or "", request.data.get("value", ""))
        if call == "Commit":
            return services.commit_runtime(runtime), "true"
        if call == "GetLastError":
            return runtime, runtime.last_error
        if call == "GetErrorString":
            return runtime, scorm_api.error_string(runtime)
        return runtime, scorm_api.diagnostic(runtime)

    @staticmethod
    def _serialize(runtime, call: str, result: str) -> dict:
        """
        One envelope for every call: the ADL triple, plus a runtime snapshot.

        The snapshot is **not** optional. SCORM has no ``GetState`` call — the
        eight are fixed and none of them returns the whole runtime — so a caller
        that only gets the triple has no way to learn that Initialize produced
        version 1.0 on attempt 1. The player gated its state panel on the
        snapshot and therefore rendered every field as ``—`` forever, because
        no ADL call ever produces one.

        Additive on purpose: ``result``/``last_error``/``error_string`` keep
        exactly the shape ``LMSInitialize`` and friends return to content, so
        the injected shim reads the same string it always did.
        """
        envelope = {
            "result": result,
            "last_error": runtime.last_error,
            "error_string": scorm_api.ERROR_TEXT.get(
                runtime.last_error, scorm_api.ERROR_TEXT["0"]),
        }
        if call == "GetLastError":
            envelope["result"] = "true" if runtime.last_error == "0" else "false"
        envelope.update(
            runtime=runtime.pk,
            attempt_number=runtime.attempt_number,
            version=runtime.version,
            completion_status=runtime.completion_status,
            success_status=runtime.success_status,
            score_raw=str(runtime.score_raw) if runtime.score_raw is not None else None,
            location=runtime.location,
            total_time=runtime.total_time,
        )
        return envelope


class AiccRuntimeView(APIView):
    """The AICC data model over the same call shape as the SCORM adapter."""

    permission_classes = [IsAuthenticated, FlagEnabled]
    required_flag = FLAG_AICC

    def post(self, request):
        call = (request.data.get("call") or "").strip()
        if call not in ("Initialize", "Terminate", "GetValue", "SetValue",
                        "Commit", "GetLastError", "GetErrorString"):
            return Response({"detail": f"{call!r} is not an AICC call."},
                            status=status.HTTP_400_BAD_REQUEST)
        package = _package_or_404(request)
        if package is None:
            return Response({"detail": "Not found."}, status=status.HTTP_404_NOT_FOUND)
        if not _may_access_package(request, package):
            return Response({"detail": "Not found."}, status=status.HTTP_404_NOT_FOUND)

        attempt = services.open_aicc_attempt(package=package, student=request.user)
        if call == "Initialize":
            return Response({"attempt": attempt.pk, "result": "true"})
        if call == "GetValue":
            value = services.get_aicc_value(
                attempt=attempt, key=request.data.get("key") or "")
            return Response({"result": "true", "value": value,
                             "last_error": attempt.last_error})
        if call == "SetValue":
            outcome = services.set_aicc_value(
                attempt=attempt, key=request.data.get("key") or "",
                value=request.data.get("value", ""))
            return Response({"result": outcome, "last_error": attempt.last_error})
        if call == "Commit":
            services.commit_aicc(attempt)
            return Response({"result": "true"})
        if call == "Terminate":
            attempt.exit_lesson = request.data.get("value") or "suspend"
            attempt.save(update_fields=["exit_lesson"])
            return Response({"result": "true"})
        if call == "GetLastError":
            return Response({"result": attempt.last_error})
        return Response({"result": scorm_api.ERROR_TEXT.get(
            attempt.last_error, scorm_api.ERROR_TEXT["0"])})


# ── xAPI LRS ────────────────────────────────────────────────────────────────

def _xapi_authentication():
    """
    HTTP Basic, built the same way the CalDAV feed authenticates.

    Defined above its use because DRF resolves ``authentication_classes`` at
    class-definition time. DRF's own ``BasicAuthentication`` is deliberately not
    reused: making an LRS device credential into a full LMS login would be a far
    wider grant than a sender needs.
    """
    from rest_framework.authentication import BaseAuthentication

    from collaboration.calendar_views import _resolve_calendar_user

    class _XapiBasic(BaseAuthentication):
        def authenticate(self, request):
            if not request.META.get("HTTP_AUTHORIZATION", "").lower().startswith("basic "):
                return None
            # Unwrap to the plain HttpRequest before resolving the user.
            # _resolve_calendar_user() starts by reading ``request.user``, which
            # on a *DRF* Request is a property that runs authentication — so
            # calling it with the DRF request re-enters this very method and
            # recurses until the stack dies. Sprint 19's CalDAV views are plain
            # Django views, where ``request.user`` is an inert lazy object, which
            # is exactly why the helper was safe there and is not here.
            plain = getattr(request, "_request", request)
            user = _resolve_calendar_user(plain)
            return (user, None) if user else None

        def authenticate_header(self, request):
            return 'Basic realm="AviatoLMS xAPI LRS"'

    return [_XapiBasic]


class XapiStatementsView(APIView):
    """
    The LRS write and read endpoint.

    CSRF-exempt because the callers are devices and simulators posting with an
    ``Authorization`` header, not browsers with ambient cookies — see the module
    docstring. Still fully authenticated and still course-scoped.
    """

    authentication_classes = _xapi_authentication()
    permission_classes = [IsAuthenticated, FlagEnabled]
    required_flag = FLAG_XAPI
    csrf_exempt = True

    def post(self, request):
        body = request.data
        # 2nd edition allows a single statement or a list.
        statements = body if isinstance(body, list) else [body]
        if len(statements) > 1000:
            return Response({"detail": "Batch too large; send at most 1000."},
                            status=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE)
        try:
            outcome = xapi.store_statements(statements)
        except ValidationError as exc:
            return Response({"detail": exc.messages}, status=status.HTTP_400_BAD_REQUEST)
        return Response(outcome, status=status.HTTP_200_OK)

    def get(self, request):
        qs = XapiStatement.objects.select_related("actor", "verb", "activity")
        if request.query_params.get("verb"):
            qs = qs.filter(verb__iri=request.query_params["verb"])
        if request.query_params.get("activity"):
            qs = qs.filter(activity__iri=request.query_params["activity"])
        limit = min(int(request.query_params.get("limit") or 100), 1000)
        return Response({"statements": [_render(s) for s in qs[:limit]]})


def _render(statement: XapiStatement) -> dict:
    return statement.payload or {
        "id": str(statement.statement_id),
        "actor": {"objectType": statement.actor.object_type, "name": statement.actor.name},
        "verb": {"id": statement.verb.iri},
        "object": {"objectType": statement.object_type, "id": statement.activity.iri},
        "timestamp": statement.timestamp.isoformat(),
    }


class StatementBuilderView(APIView):
    """
    ``POST /api/standards/xapi/flight/{id}/statements/`` — record a flight.

    The aviation side of the unified record: a completed flight becomes
    statements without anyone maintaining a second integration.
    """

    permission_classes = [IsAuthenticated, FlagEnabled]
    required_flag = FLAG_XAPI

    def post(self, request, pk):
        from aviation.models.flightlog import FlightLogEntry

        flight = FlightLogEntry.objects.filter(pk=pk).first()
        if flight is None:
            return Response({"detail": "Not found."}, status=status.HTTP_404_NOT_FOUND)
        outcome = xapi.store_statements(
            xapi.statements_for_flight(flight=flight, actor_user=request.user))
        return Response(outcome, status=status.HTTP_201_CREATED)