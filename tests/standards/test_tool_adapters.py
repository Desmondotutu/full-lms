"""
Vendor tool adapter conformance (Phase 4 Sprint 20, task 3).

The suite is organised around the three rules in ``standards.tool_adapters``'s
own docstring, because those are the contract:

1. an unauthorised tenant gets a **refusal**, never a plausible empty result;
2. a missing adapter is **loud** — there is no generic fallback;
3. vendors return **normalised ids and URLs**, and nothing above this layer
   learns which vendor it is talking to.

Each rule gets its own class, and each refusal is asserted on *both* adapters at
once (``document`` and ``video``) because the Sprint 19 lesson was that a test
written against one implementation proves nothing about its sibling.
"""

import pytest

from standards import tool_adapters

pytestmark = pytest.mark.django_db


def _all_adapter_keys():
    return ["gdrive", "microsoft365", "panopto"]


def _minimal_args(capability: str) -> dict:
    """The fewest arguments each capability needs to reach its body."""
    return {
        "list_files": {},
        "share_link": {"external_id": "abc-01"},
        "list_videos": {},
        "ready_videos": {},
        "embed_url": {"external_id": "v-abc-01"},
        "submit": {"attempt": None, "text": "x"},
        "poll": {"report": None},
        "describe": {"tool": None},
    }.get(capability, {})


@pytest.fixture(autouse=True)
def _reset_transport():
    """A leaked transport override would silently change another test's vendor."""
    yield
    tool_adapters.set_transport(None)


# ── rule 1: unauthorised is a refusal, not an empty result ──────────────────

class TestUnauthorisedRefuses:

    @pytest.mark.parametrize("key", _all_adapter_keys())
    def test_every_capability_refuses(self, key):
        """
        Called with well-formed arguments, because Python binds the signature
        before the body runs: a capability invoked with the wrong arity raises
        ``TypeError`` and never reaches ``_require``. That is not a hole — the
        dispatcher checks ``is_authorised`` *before* it dispatches, so an
        unauthorised caller is refused before an argument is ever looked at —
        but the adapter-level contract is "refuse a well-formed call", and this
        is what pins it.
        """
        adapter = tool_adapters.get_adapter(key, authorised=False)

        for capability in adapter.capabilities:
            with pytest.raises(tool_adapters.NotAuthorised) as caught:
                getattr(adapter, capability)(**_minimal_args(capability))
            assert key in caught.value.detail
            assert caught.value.remediation["action"] == "authorise_account"

    def test_refusal_precedes_any_vendor_call(self):
        """
        The transport must not be reached at all when unauthorised. An adapter
        that called the vendor and *then* refused would still have leaked a
        learner's query to a third party.
        """
        calls = []

        class Spy(tool_adapters.Transport):
            def list_files(self, *a, **kw):
                calls.append("list_files")
                return []

            def share_link(self, *a, **kw):
                calls.append("share_link")
                return "https://should-not-happen.invalid"

        adapter = tool_adapters.get_adapter(
            "gdrive", authorised=False)
        adapter.transport = Spy()

        for capability in adapter.capabilities:
            with pytest.raises(tool_adapters.NotAuthorised):
                getattr(adapter, capability)(**_minimal_args(capability))
        assert calls == []

    def test_refusal_is_not_an_empty_list(self):
        """
        The exact failure being guarded: a list comprehension over a swallowed
        ``NotAuthorised`` yields ``[]``, which reads as "no files" rather than
        "no grant". Asserted on the shape, not just the raise.
        """

        def safe_list_files(adapter):
            try:
                return adapter.list_files()
            except tool_adapters.NotAuthorised:
                return []

        result = safe_list_files(
            tool_adapters.get_adapter("gdrive", authorised=False))
        assert result == []
        # ...and the thing that must never happen is the adapter returning that
        # itself:
        with pytest.raises(tool_adapters.NotAuthorised):
            tool_adapters.get_adapter("gdrive", authorised=False).list_files()

    def test_notauthorised_carries_the_provider(self):
        with pytest.raises(tool_adapters.NotAuthorised) as caught:
            tool_adapters.get_adapter("panopto", authorised=False).list_videos()
        assert caught.value.code == "not_authorised"
        assert caught.value.remediation["provider"] == "panopto"


# ── rule 2: a missing adapter is loud ──────────────────────────────────────

class TestRegistryRefusesSilently:

    def test_unknown_provider_raises_with_remediation(self):
        with pytest.raises(tool_adapters.ToolError) as caught:
            tool_adapters.get_adapter("canvas_lms")
        assert caught.value.code == "adapter_missing"
        assert caught.value.remediation["action"] == "register_adapter"
        assert "gdrive" in caught.value.remediation["available"]

    def test_no_generic_fallback_is_substituted(self):
        """
        The failure this guards: a generic adapter quietly answering for a
        provider nobody implemented. There must be no object back at all.
        """
        try:
            adapter = tool_adapters.get_adapter("mystery_vendor")
        except tool_adapters.ToolError:
            return
        pytest.fail(f"expected a refusal, got {adapter!r}")

    def test_registry_describes_capabilities_for_the_admin_ui(self):
        rows = {r["key"]: r for r in tool_adapters.describe_registry()}
        assert set(rows) >= {"gdrive", "panopto", "turnitin", "lti13"}
        assert rows["panopto"]["capabilities"] == [
            "list_videos", "ready_videos", "embed_url"]
        assert rows["gdrive"]["requires_oauth"] is True
        assert all(r["is_custom"] is False for r in rows.values())

    def test_capabilities_name_real_methods(self):
        """
        Every advertised capability must be callable. A capability list that
        names a method the class does not have produces a 400 from the
        dispatcher for a vendor that plainly supports the operation.
        """
        for key in tool_adapters.registered_keys():
            adapter = tool_adapters.get_adapter(key, authorised=True)
            for capability in adapter.capabilities:
                assert callable(getattr(adapter, capability, None)), (
                    f"{key} advertises {capability!r} but does not define it")

    def test_register_adds_a_vendor_without_touching_the_api(self):
        class Custom(tool_adapters.DocumentLibraryAdapter):
            key = "box"
            label = "Box"

        tool_adapters.register(Custom)
        try:
            assert "box" in tool_adapters.registered_keys()
            adapter = tool_adapters.get_adapter("box", authorised=True)
            assert adapter.label == "Box"
            assert adapter.list_files()  # same contract as its siblings
            rows = {r["key"]: r for r in tool_adapters.describe_registry()}
            assert rows["box"]["is_custom"] is True
        finally:
            tool_adapters._REGISTRY.pop("box", None)
            tool_adapters._custom.pop("box", None)


# ── rule 3: vendors are normalised at the boundary ─────────────────────────

class TestNormalisation:

    @pytest.mark.parametrize("key", ["gdrive", "microsoft365"])
    def test_document_libraries_agree_on_shape(self, key):
        files = tool_adapters.get_adapter(key, authorised=True).list_files()
        assert files
        for row in files:
            assert set(row) == {
                "external_id", "name", "mime_type", "size_bytes",
                "modified_at", "owner", "web_url", "state"}

    def test_share_link_is_a_url_not_an_object(self):
        adapter = tool_adapters.get_adapter("gdrive", authorised=True)
        url = adapter.share_link("abc-01", audience="course")
        assert url.startswith("https://")
        assert "abc-01" in url
        assert "audience=course" in url

    def test_ready_videos_excludes_still_transcoding(self):
        """
        A recording reported before it is playable produces an embed that 404s
        in the player, so readiness is filtered here rather than left to every
        caller to remember.
        """
        adapter = tool_adapters.get_adapter("panopto", authorised=True)
        all_videos = adapter.list_videos()
        ready = adapter.ready_videos()

        assert len(ready) < len(all_videos), "fixture should include one pending"
        assert all(v["state"] == "ready" for v in ready)
        assert {v["external_id"] for v in ready} < {
            v["external_id"] for v in all_videos}

    def test_ready_videos_still_refuses_when_unauthorised(self):
        with pytest.raises(tool_adapters.NotAuthorised):
            tool_adapters.get_adapter(
                "panopto", authorised=False).ready_videos()

    def test_transport_is_deterministic(self):
        """
        Ids and percentages that change between runs cannot be asserted on, and
        an assertion that only holds sometimes is not an assertion.
        """
        first = tool_adapters.get_adapter("gdrive", authorised=True).list_files()
        second = tool_adapters.get_adapter("gdrive", authorised=True).list_files()
        assert first == second

    def test_drive_and_m365_do_not_collide(self):
        drive = tool_adapters.get_adapter("gdrive", authorised=True).list_files()
        m365 = tool_adapters.get_adapter(
            "microsoft365", authorised=True).list_files()
        assert [f["external_id"] for f in drive] != [
            f["external_id"] for f in m365]


# ── Turnitin: the two-phase report, through the Sprint 1 interface ─────────

class TestTurnitinOriginality:

    def _attempt(self, student, offering):
        import datetime

        from django.utils import timezone

        from assessment.models import Assessment, AssessmentAttempt

        assessment = Assessment.objects.create(
            course_offering=offering, title="Essay", status="published",
        )
        return AssessmentAttempt.objects.create(
            assessment=assessment, student=student, status="in_progress",
            deadline_at=timezone.now() + datetime.timedelta(hours=2),
        )

    def test_submit_then_poll_completes(self, student, offering, connector):
        connector("turnitin", kind="originality")
        from academic.services.originality_service import get_provider

        attempt = self._attempt(student, offering)
        provider = get_provider("turnitin")

        report = provider.submit(attempt=attempt, text="the navlog entry")
        assert report.status == "processing"
        assert report.external_reference, "the vendor id is needed to poll"

        report = provider.poll(report)
        report.refresh_from_db()
        assert report.status == "complete"
        assert report.similarity_score is not None
        assert 0 < float(report.similarity_score) <= 100
        assert report.matches
        assert report.report_url.startswith("https://")
        assert report.checked_at is not None

    def test_unauthorised_tenant_raises_rather_than_falling_back(
        self, student, offering, connector,
    ):
        """
        ``get_provider`` falls back to the internal provider for an unknown
        name. That fallback is right for a typo and dangerous for Turnitin: the
        caller would see a plausible similarity number produced by a different
        algorithm, with nothing on the page saying so. It must raise instead.
        """
        from academic.services.originality_service import get_provider

        connector("turnitin", kind="originality", authorised=False)
        attempt = self._attempt(student, offering)
        with pytest.raises(tool_adapters.NotAuthorised):
            get_provider("turnitin").submit(attempt=attempt, text="anything")

    def test_provider_resolves_authorisation_per_call(
        self, student, offering, connector,
    ):
        """
        A provider instance built once at import time would answer from a stale
        flag: refusing forever before the grant, or worse, working after it was
        revoked. The instance is the same; the answer is not.
        """
        from academic.services.originality_service import get_provider

        provider = get_provider("turnitin")
        attempt = self._attempt(student, offering)

        with pytest.raises(tool_adapters.NotAuthorised):
            provider.submit(attempt=attempt, text="before")

        row = connector("turnitin", kind="originality")
        assert provider.submit(attempt=attempt, text="after").pk

        row.is_authorised = False
        row.save(update_fields=["is_authorised"])
        with pytest.raises(tool_adapters.NotAuthorised):
            provider.submit(attempt=attempt, text="revoked")


# ── the API: refusals must be distinguishable from each other ──────────────

class TestConnectorApi:

    def _client(self, user):
        from rest_framework.test import APIClient

        from tests.standards.conftest import TEST_DOMAIN

        # SERVER_NAME keeps the suite's known host: an unexpected Host
        # makes host-sensitive handling look like a missing route.
        client = APIClient(SERVER_NAME=TEST_DOMAIN)
        client.force_authenticate(user=user)
        return client

    def _proxy(self, key, capability, **body):
        return self._client(self.user).post(
            f"/api/standards/tools/{key}/{capability}/", body, format="json")

    def test_unauthorised_is_403_naming_the_vendor(
        self, instructor, offering, connector, enable_flags,
    ):
        """
        The connector is created explicitly rather than left to chance. Without
        it this test asserted 403 on the strength of *no row existing at all* —
        and the dev seed writes an authorised, offering-scoped row into this
        very schema, at which point the endpoint correctly answers 404 and the
        test fails while the code under test is fine.
        """
        connector("gdrive", authorised=False)
        enable_flags(tools=True)
        self.user = instructor
        response = self._proxy("gdrive", "list_files", offering=offering.pk)

        assert response.status_code == 403
        assert response.data["code"] == "not_authorised"
        assert response.data["provider"] == "gdrive"
        assert response.data["remediation"]["action"] == "authorise_account"

    def test_linked_only_to_another_offering_is_404(
        self, instructor, offering, connector, enable_flags,
    ):
        """
        A connector scoped to a different course must be invisible here — and
        404, not 403, because "you may not see this" should not confirm it
        exists.
        """
        from academic.models.course import CourseOffering

        other = CourseOffering.objects.create(
            course=offering.course, term=offering.term, section="B",
            instructor=offering.instructor,
        )
        connector("gdrive", linked_to=other)
        enable_flags(tools=True)
        self.user = instructor

        response = self._proxy("gdrive", "list_files", offering=offering.pk)
        assert response.status_code == 404
        assert response.data == {"detail": "Not found."}

    def test_learner_and_grader_are_404(self, student, offering, connector,
                                       enable_flags):
        from academic.models.enrollment import Enrollment
        from academic.models.teaching import TeachingAssignment
        from tests.standards.conftest import make_user

        connector("gdrive")
        enable_flags(tools=True)

        assert Enrollment.objects.create(
            student=student, course_offering=offering, status="active")
        assert self._as(student, "gdrive", offering).status_code == 404

        # A grader marks submissions; that does not imply authority to browse
        # every document the institution holds.
        grader = make_user("grader", "instructor")
        TeachingAssignment.objects.create(
            user=grader, offering=offering, role="grader")
        assert self._as(grader, "gdrive", offering).status_code == 404

    def test_tutor_may_use_the_connector(self, instructor, offering, connector,
                                       enable_flags):
        from academic.models.teaching import TeachingAssignment
        from tests.standards.conftest import make_user

        connector("gdrive")
        enable_flags(tools=True)
        ta = make_user("ta", "instructor")
        TeachingAssignment.objects.create(
            user=ta, offering=offering, role="ta")

        assert self._as(ta, "gdrive", offering).status_code == 200

    def test_offering_instructor_is_not_locked_out(self, instructor,
                                                    offering, connector,
                                                    enable_flags):
        """
        Regression: the check consulted only ``TeachingAssignment``, so the
        person named on ``CourseOffering.instructor`` — who in most courses has
        no assignment row at all — was refused every connector. The course's
        own author could not use the course's own tools.
        """
        from academic.models.teaching import TeachingAssignment

        connector("gdrive")
        enable_flags(tools=True)
        self.user = instructor

        assert offering.instructor_id == instructor.id
        assert TeachingAssignment.objects.filter(
            user=instructor, offering=offering).count() == 0
        assert self._proxy(
            "gdrive", "list_files", offering=offering.pk).status_code == 200

    def _as(self, user, key, offering):
        self.user = user
        return self._proxy(key, "list_files", offering=offering.pk)

    def test_authorised_staff_gets_normalised_files(
        self, instructor, offering, connector, enable_flags,
    ):
        connector("gdrive")
        enable_flags(tools=True)
        self.user = instructor

        response = self._proxy("gdrive", "list_files", offering=offering.pk)
        assert response.status_code == 200
        assert isinstance(response.data, list)
        assert response.data, "an authorised connector should return something"
        assert set(response.data[0]) == {
            "external_id", "name", "mime_type", "size_bytes",
            "modified_at", "owner", "web_url", "state"}

    def test_unknown_provider_is_502_not_404(self, instructor, offering,
                                              connector, enable_flags):
        """
        The tenant has authorised a provider this deployment has no adapter
        for. 404 would send the reader looking for a missing row instead of a
        missing code path.
        """
        connector("some_unimplemented_vendor")
        enable_flags(tools=True)
        self.user = instructor

        response = self._proxy("some_unimplemented_vendor", "list_files",
                               offering=offering.pk)
        assert response.status_code == 502
        assert response.data["code"] == "adapter_missing"

    def test_unsupported_capability_is_400_listing_what_exists(
        self, instructor, offering, connector, enable_flags,
    ):
        connector("gdrive")
        enable_flags(tools=True)
        self.user = instructor

        response = self._proxy("gdrive", "embed_url", offering=offering.pk)
        assert response.status_code == 400
        assert response.data["code"] == "capability_unsupported"
        assert response.data["capabilities"] == ["list_files", "share_link"]

    def test_turnitin_capabilities_are_not_dispatchable(
        self, instructor, offering, connector, enable_flags,
    ):
        """
        ``poll`` takes a report id. Exposing it through the generic dispatcher
        would be a way to read another student's originality result, so
        Turnitin is reached only through the originality service.
        """
        connector("turnitin", kind="originality")
        enable_flags(tools=True)
        self.user = instructor

        response = self._proxy("turnitin", "poll", offering=offering.pk)
        assert response.status_code == 400
        assert "poll" in response.data["detail"]

    def test_arguments_cannot_be_smuggled(self, instructor, offering, connector,
                                          enable_flags):
        """
        The dispatcher passes only the arguments a capability declares, so a
        client cannot send one the adapter never accepted.
        """
        connector("gdrive")
        enable_flags(tools=True)
        self.user = instructor

        response = self._proxy(
            "gdrive", "share_link", offering=offering.pk,
            external_id="abc", audience="course", authorised=True,
        )
        assert response.status_code == 200
        # `authorised` was ignored — it is not in the allow-list for this
        # capability, so it cannot re-open the connector.
        assert "authorised" not in response.data

    def test_unknown_offering_is_404(self, instructor, connector, enable_flags):
        connector("gdrive")
        enable_flags(tools=True)
        self.user = instructor
        assert self._proxy(
            "gdrive", "list_files", offering=999999).status_code == 404

    def test_missing_offering_is_404_not_500(self, instructor, connector,
                                              enable_flags):
        connector("gdrive")
        enable_flags(tools=True)
        self.user = instructor
        assert self._proxy("gdrive", "list_files").status_code == 404

    def test_flag_off_is_403(self, instructor, offering, connector,
                             enable_flags):
        connector("gdrive")
        enable_flags(tools=False)
        self.user = instructor
        assert self._proxy(
            "gdrive", "list_files", offering=offering.pk).status_code == 403

    def test_connectors_cannot_be_authorised_through_the_api(self, connector,
                                                             enable_flags):
        """
        ``is_authorised`` records a grant completed out of band. An endpoint
        that could set it would let any staff account grant the institution a
        vendor account — which is exactly the sort of thing a read-only
        viewset exists to make impossible.

        The flag is switched **on** deliberately: with it off, every method
        returns 403 and this test would pass whatever the viewset allowed,
        proving nothing about the write contract.
        """
        from standards.models import ToolConnector
        from tests.standards.conftest import make_user

        row = connector("gdrive", authorised=False)
        enable_flags(tools=True)
        before = ToolConnector.objects.count()
        client = self._client(make_user("boss", "institution_admin"))

        # The collection exists but accepts no writes — 405, because the route
        # resolves and the viewset declines the verb.
        for method in ("post", "put", "patch", "delete"):
            response = getattr(client, method)(
                "/api/standards/tools/", {}, format="json")
            assert response.status_code == 405, f"{method} on the collection"

        # There is no detail route at all — 404. The two codes differ because
        # the refusals are different: one is a view declining a verb, the other
        # a URL that was never registered. Neither mutates anything, which is
        # the property that actually matters and is asserted below.
        response = client.patch("/api/standards/tools/1/", {}, format="json")
        assert response.status_code == 404

        # The property that matters: none of it changed the grant.
        assert ToolConnector.objects.count() == before
        # `.get()` on the table raises as soon as the dev seed shares this
        # schema. The claim under test is about *this* row's grant.
        assert not ToolConnector.objects.get(pk=row.pk).is_authorised

    def test_list_reports_authorisation_and_offerable_kinds(
        self, instructor, offering, connector, enable_flags,
    ):
        connector("gdrive")
        connector("panopto", kind="video_library", authorised=False)
        enable_flags(tools=True)

        # Registry is admin-only (28 Dec 2026); instructor is refused.
        assert self._client(instructor).get(
            "/api/standards/tools/").status_code == 403
        from tests.standards.conftest import make_user

        admin = make_user("boss", "institution_admin")
        response = self._client(admin).get("/api/standards/tools/")
        assert response.status_code == 200
        rows = {r["provider_key"]: r for r in response.data["results"]}
        assert rows["gdrive"]["is_authorised"] is True
        assert rows["panopto"]["is_authorised"] is False
        assert rows["panopto"]["capabilities"] == [
            "list_videos", "ready_videos", "embed_url"]
        assert rows["gdrive"]["offerable_kinds"] == ["document_library"]
        assert rows["panopto"]["offerable_kinds"] == ["video_library"]

    def test_registry_endpoint_lists_unauthorised_vendors_too(self, instructor,
                                                             enable_flags):
        enable_flags(tools=True)
        assert self._client(instructor).get(
            "/api/standards/tools/registry/").status_code == 403
        from tests.standards.conftest import make_user

        admin = make_user("boss", "institution_admin")
        response = self._client(admin).get("/api/standards/tools/registry/")
        assert response.status_code == 200
        assert {r["key"] for r in response.data} >= {
            "gdrive", "panopto", "turnitin"}


# ── the suite must survive the database it shares with development ──────────

class TestAmbientSeedIsolation:
    """
    Guard on the guard.

    Every test above passes against an empty ``ToolConnector`` table, and
    ``tests/conftest.py`` reuses the development tenant's ``test`` schema
    rather than building a throwaway database. So "the table is empty" was an
    unstated precondition on the whole file: run ``manage.py seed_tenant_data
    --schema=test`` — which the browser pass does, and which this sprint ran —
    and the suite collapses on ``UniqueViolation`` against rows no test
    created.

    Each test here builds that state *inside* the test and then asserts the
    behaviour that matters regardless, so they fail if the ``connector``
    fixture regresses to an ``INSERT`` or if a refusal test stops stating the
    state it depends on. Testing the fixture's helper directly would have
    passed the whole time: the fault was never in ``_make``, it was in what
    the file assumed about the world around it.
    """

    def _plant_seed_state(self, offering):
        """Exactly what ``_seed_tool_connectors`` leaves in this schema.

        Written with ``get_or_create`` because the guard has to hold in both
        states it exists to distinguish: an empty schema and one the seed has
        already run against. A guard that only worked in the empty case would
        have passed through the entire failure it was written for.
        """
        from academic.models.course import CourseOffering
        from standards.models import ToolConnector, ToolConnectorLink

        other = CourseOffering.objects.create(
            course=offering.course, term=offering.term, section="Z",
            instructor=offering.instructor)
        seeded, _ = ToolConnector.objects.get_or_create(
            provider_key="gdrive",
            defaults={"kind": "document_library", "is_authorised": True})
        seeded.kind = "document_library"
        seeded.is_authorised = True
        seeded.save(update_fields=["kind", "is_authorised", "updated_at"])
        seeded.offerings.all().delete()
        ToolConnectorLink.objects.create(
            connector=seeded, course_offering=other)
        return seeded

    def test_fixture_reuses_an_ambient_seeded_connector(self, offering,
                                                        connector):
        self._plant_seed_state(offering)

        row = connector("gdrive")

        from standards.models import ToolConnector

        assert ToolConnector.objects.filter(provider_key="gdrive").count() == 1
        assert row.is_authorised is True
        # The scope this test asked for, not the seed's: an inherited link is
        # what makes an offering-scoped refusal quietly unreachable.
        assert row.offerings.count() == 0

    def test_refusal_is_unaffected_by_an_ambient_authorised_connector(
        self, instructor, offering, connector, enable_flags,
    ):
        """
        The precise failure that was observed. A seeded connector is
        authorised and linked to a *different* offering, so the endpoint
        answers 404 — correct behaviour, wrong assertion. Stating the
        precondition is what keeps the test testing its own subject.
        """
        from rest_framework.test import APIClient

        from tests.standards.conftest import TEST_DOMAIN

        self._plant_seed_state(offering)
        connector("gdrive", authorised=False)
        enable_flags(tools=True)

        client = APIClient(SERVER_NAME=TEST_DOMAIN)
        client.force_authenticate(user=instructor)
        response = client.post(
            "/api/standards/tools/gdrive/list_files/",
            {"offering": offering.pk}, format="json")

        assert response.status_code == 403, response.data
        assert response.data["code"] == "not_authorised"
        assert response.data["remediation"]["action"] == "authorise_account"