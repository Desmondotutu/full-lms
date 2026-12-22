"""
P3 integrations: real Monday transport + SIS flat-file.

Monday HTTP is mocked at the httpx client seam (the library the codebase
already uses for outbound HTTP); no test makes a network call. The
honesty rule under test throughout: unconfigured = not_configured state,
never fake data; the local fake needs the explicit opt-in flag.
"""

import hashlib
import hmac
import json
from unittest import mock

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError

from connectors import adapters, monday_transport, sis_flatfile
from connectors.models import ExternalConnector, IncomingWebhook, SyncMapping

TEST_DOMAIN = "test.localhost"


@pytest.fixture(autouse=True)
def _clean_config(settings):
    settings.MONDAY_API_TOKEN = ""
    settings.MONDAY_BOARD_ID = ""
    settings.MONDAY_WEBHOOK_SECRET = ""
    settings.CONNECTORS_INBOUND_WEBHOOK_SECRET = ""
    settings.CONNECTORS_ALLOW_LOCAL_FAKES = False
    yield
    adapters.set_transport(None, system="monday")


@pytest.fixture
def admin(db):
    from django.test import Client

    from accounts.models import CustomUser

    user = CustomUser.objects.create_user(
        email="p3admin@aviatolms.com", password="ConnTest123!",
        role="institution_admin", is_staff=True, is_active=True)
    client = Client(SERVER_NAME=TEST_DOMAIN)
    client.force_login(user)
    return client, user


@pytest.fixture
def monday(db):
    row = ExternalConnector.objects.create(
        system="monday", is_authorised=True,
        settings_json={"board_id": "12345"})
    SyncMapping.objects.create(
        connector=row, external_entity="item",
        external_field="compliance_item", platform_entity="compliance",
        platform_field="title")
    return row


def _mock_httpx(payload, status_code=200):
    """Patch httpx.Client in the transport module; return (patcher, calls)."""
    calls = []

    class FakeResponse:
        def __init__(self):
            self.status_code = status_code
            self.text = json.dumps(payload)

        def json(self):
            return payload

    class FakeClient:
        def __init__(self, *a, **kw):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def post(self, url, json=None, headers=None):
            calls.append({"url": url, "json": json, "headers": headers})
            return FakeResponse()

    return mock.patch.object(monday_transport.httpx, "Client", FakeClient), calls


BOARD_PAYLOAD = {"data": {"boards": [{
    "id": "12345", "name": "Ops",
    "items_page": {"cursor": None, "items": [
        {"id": "9001", "name": "TG7 audit",
         "group": {"title": "Compliance Tracker"},
         "column_values": [
             {"id": "text_1", "text": "TG7 audit", "value": None,
              "type": "text", "column": {"title": "Compliance Item"}},
             {"id": "status_1", "text": "In progress", "value": None,
              "type": "status", "column": {"title": "Status"}},
             {"id": "empty_1", "text": "", "value": None,
              "type": "text", "column": {"title": "Owner"}},
         ]},
    ]}}]}}


class TestMondayNotConfigured:
    def test_status_shows_not_configured(self, monday, admin):
        client, _ = admin
        response = client.get("/api/connectors/monday/status/")
        assert response.status_code == 200, response.content
        body = response.json()
        assert body["state"] == "not_configured"
        assert body["configured"] is False
        assert body["transport"] == "none"
        assert "MONDAY_API_TOKEN" in body["missing_config"]
        assert body["has_api_token"] is False

    def test_status_without_connector_row_still_reports_monday(self, admin):
        client, _ = admin
        body = client.get("/api/connectors/status/").json()
        monday_row = next(r for r in body["results"]
                          if r["system"] == "monday")
        assert monday_row["state"] == "not_configured"
        sis_row = next(r for r in body["results"]
                       if r["system"] == "sis_flatfile")
        assert sis_row["state"] == "configured"

    def test_sync_refuses_instead_of_fake_data(self, monday, admin):
        from connectors.models import SyncedExternalItem

        client, _ = admin
        response = client.post("/api/connectors/monday/sync/",
                               {"direction": "pull", "entity": "item"},
                               content_type="application/json")
        assert response.status_code == 503, response.content
        assert response.json()["code"] == "not_configured"
        assert SyncedExternalItem.objects.count() == 0
        # The failure is the last-sync result the status API reports.
        body = client.get("/api/connectors/monday/status/").json()
        assert body["last_sync_result"]["status"] == "failed"
        assert body["last_sync_result"]["code"] == "not_configured"

    def test_local_fake_only_with_explicit_flag(self, monday, admin, settings):
        client, _ = admin
        settings.CONNECTORS_ALLOW_LOCAL_FAKES = True
        body = client.get("/api/connectors/monday/status/").json()
        assert body["state"] == "local_fake"
        response = client.post("/api/connectors/monday/sync/",
                               {"direction": "pull", "entity": "item"},
                               content_type="application/json")
        assert response.status_code == 200, response.content


class TestMondayRealTransport:
    @pytest.fixture(autouse=True)
    def _configured(self, settings):
        settings.MONDAY_API_TOKEN = "test-token-not-a-secret"
        settings.MONDAY_BOARD_ID = "12345"

    def test_pull_board_over_graphql(self, monday, admin):
        from connectors.models import SyncedExternalItem

        client, _ = admin
        patcher, calls = _mock_httpx(BOARD_PAYLOAD)
        with patcher:
            response = client.post("/api/connectors/monday/sync/",
                                   {"direction": "pull", "entity": "item"},
                                   content_type="application/json")
        assert response.status_code == 200, response.content
        assert calls[0]["url"] == "https://api.monday.com/v2"
        assert calls[0]["headers"]["Authorization"] == "test-token-not-a-secret"
        assert "items_page" in calls[0]["json"]["query"]
        assert calls[0]["json"]["variables"]["boardId"] == ["12345"]
        report = response.json()
        # compliance_item is mapped -> applied; name/status unmapped -> skipped.
        assert any(c["external_id"] == "9001" for c in report["applied"])
        skipped_fields = {s.get("field") for s in report["skipped"]}
        assert {"name", "status"} <= skipped_fields
        item = SyncedExternalItem.objects.get(external_id="9001")
        assert item.fields == {"title": "TG7 audit"}
        body = client.get("/api/connectors/monday/status/").json()
        assert body["state"] == "configured"
        assert body["last_sync_at"] is not None
        assert body["last_sync_result"]["status"] == "ok"

    def test_push_create_update(self, monday, admin):
        monday.settings_json = {"board_id": "12345", "push_item_id": "9001",
                                "push_body": "Synced from UTOP"}
        monday.save(update_fields=["settings_json"])
        client, _ = admin
        patcher, calls = _mock_httpx(
            {"data": {"create_update": {"id": "555"}}})
        with patcher:
            response = client.post("/api/connectors/monday/sync/",
                                   {"direction": "push", "entity": "item"},
                                   content_type="application/json")
        assert response.status_code == 200, response.content
        assert "create_update" in calls[0]["json"]["query"]
        assert calls[0]["json"]["variables"] == {
            "itemId": "9001", "body": "Synced from UTOP"}
        assert response.json()["applied"]

    def test_push_change_column_values(self, monday, admin):
        monday.settings_json = {
            "board_id": "12345", "push_item_id": "9001",
            "push_column_values": {"status_1": {"label": "Done"}}}
        monday.save(update_fields=["settings_json"])
        client, _ = admin
        patcher, calls = _mock_httpx(
            {"data": {"change_multiple_column_values": {"id": "9001"}}})
        with patcher:
            response = client.post("/api/connectors/monday/sync/",
                                   {"direction": "push", "entity": "item"},
                                   content_type="application/json")
        assert response.status_code == 200, response.content
        assert "change_multiple_column_values" in calls[0]["json"]["query"]
        assert json.loads(calls[0]["json"]["variables"]["columnValues"]) == {
            "status_1": {"label": "Done"}}

    def test_push_without_target_is_not_fake_success(self, monday, admin):
        client, _ = admin
        patcher, calls = _mock_httpx({"data": {}})
        with patcher:
            response = client.post("/api/connectors/monday/sync/",
                                   {"direction": "push", "entity": "item"},
                                   content_type="application/json")
        assert response.status_code == 200
        report = response.json()
        assert report["applied"] == []
        assert "monday_push_not_configured" in report["skipped"][0]["reason"]
        assert calls == []  # nothing was sent anywhere

    def test_auth_failure_is_loud(self, monday, admin):
        client, _ = admin
        patcher, _ = _mock_httpx({"errors": [{"message": "nope"}]},
                                 status_code=401)
        with patcher:
            response = client.post("/api/connectors/monday/sync/",
                                   {"direction": "pull", "entity": "item"},
                                   content_type="application/json")
        assert response.status_code == 502
        assert response.json()["code"] == "monday_auth_failed"

    def test_graphql_error_is_loud(self, monday, admin):
        client, _ = admin
        patcher, _ = _mock_httpx(
            {"errors": [{"message": "Board not found"}]})
        with patcher:
            response = client.post("/api/connectors/monday/sync/",
                                   {"direction": "pull", "entity": "item"},
                                   content_type="application/json")
        assert response.status_code == 502
        assert "Board not found" in response.json()["detail"]


class TestMondayWebhook:
    def test_challenge_is_echoed(self, monday, admin):
        client, _ = admin
        response = client.post("/api/connectors/monday/webhook/",
                               {"challenge": "abc-challenge-123"},
                               content_type="application/json")
        assert response.status_code == 200
        assert response.json() == {"challenge": "abc-challenge-123"}
        assert IncomingWebhook.objects.count() == 0

    def test_real_monday_event_shape_dedupes(self, monday, admin):
        client, _ = admin
        body = {"event": {"type": "change_column_value", "boardId": 12345,
                          "pulseId": 9001, "triggerTime": "2026-12-22T10:00:00Z"}}
        first = client.post("/api/connectors/monday/webhook/", body,
                            content_type="application/json")
        second = client.post("/api/connectors/monday/webhook/", body,
                             content_type="application/json")
        assert first.json() == {"duplicate": False,
                                "event_type": "change_column_value"}
        assert second.json() == {"duplicate": True}
        assert IncomingWebhook.objects.count() == 1

    def test_webhook_secret_env_name_verifies(self, monday, admin, settings):
        settings.MONDAY_WEBHOOK_SECRET = "monday-signing-secret"
        client, _ = admin
        body = b'{"delivery_id": "m-1", "event_type": "x"}'
        signature = hmac.new(b"monday-signing-secret", body,
                             hashlib.sha256).hexdigest()
        ok = client.post("/api/connectors/monday/webhook/", body,
                         content_type="application/json",
                         HTTP_X_AVIATO_SIGNATURE=signature)
        assert ok.status_code == 200
        bad = client.post("/api/connectors/monday/webhook/", body,
                          content_type="application/json",
                          HTTP_X_AVIATO_SIGNATURE="0" * 64)
        assert bad.status_code == 401


# ── SIS flat-file ───────────────────────────────────────────────────────────

USERS_CSV = """external_id,email,first_name,last_name,role,status
SIS-1001,ada@example.edu,Ada,Lovelace,student,active
SIS-1002,grace@example.edu,Grace,Hopper,instructor,active
SIS-1003,not-an-email,Bad,Row,student,active
SIS-1004,ada@example.edu,Duplicate,Email,student,active
"""

COURSES_CSV = """course_code,title,credits,level,institution_short_name,term_code,section,offering_status,capacity,instructor_email
AV101,Avionics Fundamentals,3,undergraduate,SA,FA2026,01,open,30,grace@example.edu
AV102,,3,undergraduate,SA,FA2026,01,open,30,
AV103,Ghost Instructor Course,3,undergraduate,SA,FA2026,01,open,30,nobody@example.edu
"""

ENROLMENTS_CSV = """user_external_id,email,course_code,term_code,section,status
SIS-1001,,AV101,FA2026,01,enrolled
SIS-9999,,AV101,FA2026,01,enrolled
SIS-1001,,AV404,FA2026,01,enrolled
SIS-1002,,AV101,FA2026,01,enrolled
"""


@pytest.fixture
def institution_term(db):
    import datetime

    from academic.models.institution import AcademicSession, Institution, Term

    today = datetime.date.today()
    inst = Institution.objects.create(name="SIS Academy", short_name="SA")
    session = AcademicSession.objects.create(
        institution=inst, name="2026", code="2026", start_date=today,
        end_date=today.replace(year=today.year + 1))
    term = Term.objects.create(
        session=session, name="Fall", code="FA2026", start_date=today,
        end_date=today.replace(year=today.year + 1), registration_open=today,
        registration_close=today.replace(year=today.year + 1),
        add_deadline=today, drop_deadline=today.replace(year=today.year + 1),
        grade_submission_deadline=today.replace(year=today.year + 1))
    return inst, term


class TestSISImport:
    def test_import_report_and_records(self, institution_term):
        from academic.models.course import Course, CourseOffering
        from academic.models.enrollment import Enrollment
        from accounts.models import CustomUser

        report = sis_flatfile.import_sis_texts(
            users=USERS_CSV, courses=COURSES_CSV, enrolments=ENROLMENTS_CSV)
        users = report["files"]["users"]
        # ada + grace created; bad email errors; SIS-1004 is a new
        # staff_id carrying ada's email -> clash error. 2 created, 2 errors.
        assert users["created"] == 2
        assert users["error_count"] == 2
        assert any("invalid email" in e["message"] for e in users["errors"])
        assert any("belongs to another user" in e["message"]
                   for e in users["errors"])

        courses = report["files"]["courses"]
        assert courses["created"] == 1
        assert courses["error_count"] == 2  # missing title, ghost instructor
        assert Course.objects.filter(code="AV101").exists()
        assert not Course.objects.filter(code="AV103").exists()
        offering = CourseOffering.objects.get(course__code="AV101")
        assert offering.instructor.email == "grace@example.edu"

        enrolments = report["files"]["enrolments"]
        assert enrolments["created"] == 1
        assert enrolments["error_count"] == 3  # unknown user/course/role
        assert Enrollment.objects.filter(
            student__email="ada@example.edu", status="active",
            enrollment_source="sis_flatfile").exists()

        ada = CustomUser.objects.get(email="ada@example.edu")
        assert ada.staff_id == "SIS-1001"
        assert not ada.has_usable_password()  # never an invented password

    def test_reimport_is_idempotent_and_updates(self, institution_term):
        from academic.models.enrollment import Enrollment
        from accounts.models import CustomUser

        sis_flatfile.import_sis_texts(users=USERS_CSV, courses=COURSES_CSV,
                                      enrolments=ENROLMENTS_CSV)
        second = sis_flatfile.import_sis_texts(
            users=USERS_CSV, courses=COURSES_CSV, enrolments=ENROLMENTS_CSV)
        assert second["totals"]["created"] == 0
        assert CustomUser.objects.filter(email="ada@example.edu").count() == 1
        assert Enrollment.objects.count() == 1

        changed = sis_flatfile.import_sis_texts(
            users="external_id,email,first_name,last_name,role,status\n"
                  "SIS-1001,ada@example.edu,Ada,Byron,student,inactive\n",
            enrolments="user_external_id,course_code,term_code,section,status\n"
                       "SIS-1001,AV101,FA2026,01,dropped\n")
        assert changed["files"]["users"]["updated"] == 1
        assert changed["files"]["enrolments"]["updated"] == 1
        ada = CustomUser.objects.get(email="ada@example.edu")
        assert ada.last_name == "Byron" and ada.is_active is False
        assert Enrollment.objects.get().status == "dropped"

    def test_dry_run_writes_nothing(self, institution_term):
        from accounts.models import CustomUser

        report = sis_flatfile.import_sis_texts(users=USERS_CSV, dry_run=True)
        assert report["dry_run"] is True
        assert report["files"]["users"]["created"] == 2
        assert not CustomUser.objects.filter(
            email="ada@example.edu").exists()

    def test_api_import_json_and_multipart(self, institution_term, admin):
        from django.core.files.uploadedfile import SimpleUploadedFile

        client, _ = admin
        response = client.post(
            "/api/connectors/sis/import/",
            {"users_csv": USERS_CSV, "courses_csv": COURSES_CSV,
             "enrolments_csv": ENROLMENTS_CSV},
            content_type="application/json")
        assert response.status_code == 200, response.content
        assert response.json()["totals"]["created"] == 4

        response = client.post(
            "/api/connectors/sis/import/",
            {"users": SimpleUploadedFile("users.csv", USERS_CSV.encode())})
        assert response.status_code == 200, response.content
        assert response.json()["files"]["users"]["created"] == 0

        empty = client.post("/api/connectors/sis/import/", {},
                            content_type="application/json")
        assert empty.status_code == 400

    def test_command_import_from_directory(self, institution_term, tmp_path):
        (tmp_path / "users.csv").write_text(USERS_CSV)
        (tmp_path / "courses.csv").write_text(COURSES_CSV)
        (tmp_path / "enrolments.csv").write_text(ENROLMENTS_CSV)
        # Row errors present -> non-zero exit for scheduler alerting.
        with pytest.raises(CommandError):
            call_command("sync_sis_flatfile", dir=str(tmp_path))
        # ...but the good rows landed, and --allow-errors exits clean.
        call_command("sync_sis_flatfile", dir=str(tmp_path),
                     allow_errors=True)
        from accounts.models import CustomUser
        assert CustomUser.objects.filter(email="ada@example.edu").exists()

    def test_command_missing_directory(self, db, tmp_path):
        with pytest.raises(CommandError):
            call_command("sync_sis_flatfile", dir=str(tmp_path / "nope"))


class TestGradeExport:
    def test_export_published_only_latest_version(self, institution_term,
                                                   admin):
        from academic.models.course import Course, CourseOffering
        from academic.models.gradebook import GradeRecord
        from accounts.models import CustomUser

        inst, term = institution_term
        sis_flatfile.import_sis_texts(users=USERS_CSV, courses=COURSES_CSV)
        ada = CustomUser.objects.get(email="ada@example.edu")
        offering = CourseOffering.objects.get(course__code="AV101")
        GradeRecord.objects.create(student=ada, course_offering=offering,
                                   total_score="80.00", letter_grade="B",
                                   state="draft", version=1)
        GradeRecord.objects.create(student=ada, course_offering=offering,
                                   total_score="87.50", letter_grade="B",
                                   state="published", version=2)

        text = sis_flatfile.export_grades_csv()
        lines = text.strip().splitlines()
        assert lines[0] == ("external_id,username,course_code,term_code,"
                            "section,total_score,letter_grade,state,"
                            "version,published_at")
        assert len(lines) == 2
        assert lines[1].startswith(
            "SIS-1001,ada@example.edu,AV101,FA2026,01,87.50,B,published,2,")

        client, _ = admin
        response = client.get("/api/connectors/sis/grades/export/",
                              {"course_code": "AV101"})
        assert response.status_code == 200
        assert response["Content-Type"] == "text/csv"
        assert b"87.50" in response.content
        assert Course.objects.filter(code="AV101").exists()
