"""Phase 6 Hospitality & Property tests."""
import uuid
from datetime import timedelta

import threading

import pytest
from django.test import TransactionTestCase
from django.utils import timezone
from rest_framework.test import APIClient

from accounts.models.custom_user import CustomUser

TEST_DOMAIN = "test.localhost"
TEST_PASSWORD = "Phase6Test123!"
CONTACTS = "/api/hospitality/contacts/"
INQUIRIES = "/api/hospitality/inquiries/"
ASSETS = "/api/hospitality/assets/"
BOOKINGS = "/api/hospitality/bookings/"


def _user(prefix, role, **extra):
    suffix = uuid.uuid4().hex[:8]
    return CustomUser.objects.create_user(
        email=f"{prefix}_{suffix}@aviatolms.com",
        password=TEST_PASSWORD,
        first_name=extra.pop("first_name", prefix.title()),
        last_name=extra.pop("last_name", "Tester"),
        role=role,
        is_active=True,
        **extra,
    )


def _client(user):
    c = APIClient(SERVER_NAME=TEST_DOMAIN)
    c.force_authenticate(user)
    return c


@pytest.fixture
def staff(db):
    # Hospitality is admin-only since 28 Dec 2026 (hospitality.manage).
    return _user("hospstaff", "institution_admin")


@pytest.fixture
def student(db):
    return _user("hospstudent", "student")


def _contact(c, name="Ada Guest", **extra):
    r = c.post(CONTACTS, {
        "full_name": name,
        "email": extra.pop("email", f"{uuid.uuid4().hex[:6]}@example.com"),
        **extra,
    }, format="json")
    assert r.status_code in (200, 201), r.content
    return r.data


def _asset(c, name="Room 101", **extra):
    r = c.post(ASSETS, {"name": name, "category": "room", "rate": "25000.00", **extra}, format="json")
    assert r.status_code == 201, r.content
    return r.data


def _booking(c, contact_id, asset_id, start, end, **extra):
    r = c.post(BOOKINGS, {
        "contact": contact_id, "asset": asset_id,
        "checkin_window_start": start.isoformat(),
        "checkin_window_end": end.isoformat(),
        **extra,
    }, format="json")
    assert r.status_code == 201, r.content
    return r.data


class TestHospitalityAccess:
    def test_student_is_refused(self, staff, student):
        s = _client(student)
        assert s.get(CONTACTS).status_code == 403
        assert s.get(BOOKINGS).status_code == 403
        assert s.get("/api/hospitality/frontdesk/").status_code == 403
        assert s.get("/api/hospitality/summary/").status_code == 403
        assert s.post(CONTACTS, {"full_name": "No"}, format="json").status_code == 403

    def test_staff_can_read_boards(self, staff):
        c = _client(staff)
        r = c.get("/api/hospitality/frontdesk/")
        assert r.status_code == 200, r.content
        assert r.data["arrivals"] == []
        r = c.get("/api/hospitality/summary/")
        assert r.status_code == 200, r.content
        assert r.data["assets_total"] == 0


class TestContactAndInquiry:
    def test_contact_dedupes_and_verifies_identity(self, staff):
        c = _client(staff)
        first = _contact(c, email="same@example.com")
        second = _contact(c, name="Ada G.", email="same@example.com")
        assert second["id"] == first["id"]
        assert second["full_name"] == "Ada G."
        assert second["identity_verified"] is False

        r = c.post(f"{CONTACTS}{first['id']}/verify/", {
            "doc_type": "Passport", "doc_number": "P123456",
        }, format="json")
        assert r.status_code == 200, r.content
        assert r.data["identity_verified"] is True
        assert r.data["identity_doc_number"] == "P123456"

        r = c.post(f"{CONTACTS}{first['id']}/verify/", {
            "doc_type": "", "doc_number": "",
        }, format="json")
        assert r.status_code == 400

    def test_inquiry_triage_flow_and_action_prompt(self, staff):
        c = _client(staff)
        contact = _contact(c)
        r = c.post(INQUIRIES, {
            "channel": "phone", "subject": "Room for two nights",
            "contact": contact["id"],
        }, format="json")
        assert r.status_code == 201, r.content
        inquiry = r.data
        assert inquiry["stage"] == "new"
        assert inquiry["action_required"] is True

        # New cannot jump straight to booking intent.
        r = c.post(f"{INQUIRIES}{inquiry['id']}/triage/", {
            "stage": "wants_to_book",
        }, format="json")
        assert r.status_code == 400

        r = c.post(f"{INQUIRIES}{inquiry['id']}/triage/", {
            "stage": "in_progress",
        }, format="json")
        assert r.status_code == 200, r.content
        assert r.data["action_required"] is True

        r = c.post(f"{INQUIRIES}{inquiry['id']}/triage/", {
            "stage": "wants_to_book",
        }, format="json")
        assert r.status_code == 200, r.content
        assert r.data["stage"] == "wants_to_book"
        assert r.data["action_required"] is True

        r = c.post(f"{INQUIRIES}{inquiry['id']}/triage/", {
            "stage": "resolved_closed", "closed_reason": "Booked by phone",
        }, format="json")
        assert r.status_code == 200, r.content
        assert r.data["action_required"] is False
        assert r.data["closed_reason"] == "Booked by phone"


class TestBookingLifecycle:
    def _prepared(self, c, *, verify=False, **asset_extra):
        contact = _contact(c)
        if verify:
            c.post(f"{CONTACTS}{contact['id']}/verify/", {
                "doc_type": "Passport", "doc_number": "P123456",
            }, format="json")
        asset = _asset(c, **asset_extra)
        start = timezone.now() + timedelta(days=1)
        end = start + timedelta(days=2)
        booking = _booking(c, contact["id"], asset["id"], start, end)
        return contact, asset, booking, start, end

    def test_full_flow_and_identity_gate(self, staff):
        from hospitality.models import HospitalityAsset
        c = _client(staff)
        contact, asset, booking, _, _ = self._prepared(c, verify=False)
        assert booking["stage"] == "pending"

        r = c.post(f"{BOOKINGS}{booking['id']}/confirm/", {}, format="json")
        assert r.status_code == 200, r.content
        assert r.data["stage"] == "confirmed"
        assert HospitalityAsset.objects.get(pk=asset["id"]).status == "reserved"

        # Check-in is blocked until the ID is verified.
        r = c.post(f"{BOOKINGS}{booking['id']}/checkin/", {}, format="json")
        assert r.status_code == 400
        assert "identity" in str(r.content).lower()
        booking_row = HospitalityAsset.objects.get(pk=asset["id"])
        assert booking_row.status == "reserved"

        r = c.post(f"{CONTACTS}{contact['id']}/verify/", {
            "doc_type": "Passport", "doc_number": "P123456",
        }, format="json")
        assert r.status_code == 200

        r = c.post(f"{BOOKINGS}{booking['id']}/checkin/", {}, format="json")
        assert r.status_code == 200, r.content
        assert r.data["stage"] == "checked_in"
        assert r.data["arrival_status"] == "arrived"
        assert HospitalityAsset.objects.get(pk=asset["id"]).status == "occupied"

        # Damage at checkout needs a note and moves the asset to maintenance.
        r = c.post(f"{BOOKINGS}{booking['id']}/checkout/", {
            "damage_found": True, "audit_notes": "",
        }, format="json")
        assert r.status_code == 400
        r = c.post(f"{BOOKINGS}{booking['id']}/checkout/", {
            "damage_found": True, "audit_notes": "Broken lamp",
        }, format="json")
        assert r.status_code == 200, r.content
        assert r.data["stage"] == "checked_out"
        assert r.data["damage_found"] is True
        assert HospitalityAsset.objects.get(pk=asset["id"]).status == "maintenance"

        from hospitality.models import HousekeepingTask
        assert HousekeepingTask.objects.filter(
            booking_id=booking["id"], task_type="maintenance",
        ).exists()

    def test_clean_checkout_releases_asset_and_creates_turnover(self, staff):
        from hospitality.models import HospitalityAsset, HousekeepingTask
        c = _client(staff)
        _, asset, booking, _, _ = self._prepared(c, verify=True)
        c.post(f"{BOOKINGS}{booking['id']}/confirm/", {}, format="json")
        c.post(f"{BOOKINGS}{booking['id']}/checkin/", {}, format="json")
        r = c.post(f"{BOOKINGS}{booking['id']}/checkout/", {
            "damage_found": False,
        }, format="json")
        assert r.status_code == 200, r.content
        assert HospitalityAsset.objects.get(pk=asset["id"]).status == "available"
        task = HousekeepingTask.objects.get(booking_id=booking["id"])
        assert task.task_type == "turnover"
        assert task.status == "open"

        r = c.post(f"/api/hospitality/housekeeping-tasks/{task.id}/complete/", {}, format="json")
        assert r.status_code == 200, r.content
        assert r.data["status"] == "done"

    def test_overlap_rejected_and_double_confirm_keeps_one_booking(self, staff):
        c = _client(staff)
        contact, asset, booking, start, end = self._prepared(c, verify=True)
        r = c.post(BOOKINGS, {
            "contact": contact["id"], "asset": asset["id"],
            "checkin_window_start": (start + timedelta(hours=1)).isoformat(),
            "checkin_window_end": (end - timedelta(hours=1)).isoformat(),
        }, format="json")
        assert r.status_code == 400
        assert "overlap" in str(r.content).lower()

        other_contact = _contact(c, "Second Guest")
        later_start = end + timedelta(days=1)
        later_end = later_start + timedelta(days=1)
        second = _booking(c, other_contact["id"], asset["id"], later_start, later_end)

        r = c.post(f"{BOOKINGS}{booking['id']}/confirm/", {}, format="json")
        assert r.status_code == 200
        r = c.post(f"{BOOKINGS}{second['id']}/confirm/", {}, format="json")
        # Non-overlapping bookings may both be confirmed.
        assert r.status_code == 200, r.content

    def test_no_show_and_cancel_release_asset(self, staff):
        from hospitality.models import HospitalityAsset
        c = _client(staff)
        contact = _contact(c, "No Show Guest")
        asset = _asset(c, "Room 202")
        past_start = timezone.now() - timedelta(days=2)
        past_end = timezone.now() - timedelta(days=1)
        booking = _booking(c, contact["id"], asset["id"], past_start, past_end)
        r = c.post(f"{BOOKINGS}{booking['id']}/confirm/", {}, format="json")
        assert r.status_code == 200
        assert HospitalityAsset.objects.get(pk=asset["id"]).status == "reserved"

        r = c.post(f"{BOOKINGS}{booking['id']}/no-show/", {}, format="json")
        assert r.status_code == 200, r.content
        assert r.data["stage"] == "no_show"
        assert HospitalityAsset.objects.get(pk=asset["id"]).status == "available"

        asset2 = _asset(c, "Room 203")
        start = timezone.now() + timedelta(days=3)
        booking2 = _booking(c, contact["id"], asset2["id"], start, start + timedelta(days=1))
        r = c.post(f"{BOOKINGS}{booking2['id']}/confirm/", {}, format="json")
        assert r.status_code == 200
        r = c.post(f"{BOOKINGS}{booking2['id']}/cancel/", {
            "reason": "Guest changed plans",
        }, format="json")
        assert r.status_code == 200, r.content
        assert r.data["stage"] == "cancelled"
        assert HospitalityAsset.objects.get(pk=asset2["id"]).status == "available"

    def test_manual_asset_reserve_and_release(self, staff):
        from hospitality.models import HospitalityAsset
        c = _client(staff)
        asset = _asset(c, "Conference A")
        r = c.post(f"{ASSETS}{asset['id']}/reserve/", {}, format="json")
        assert r.status_code == 200, r.content
        assert HospitalityAsset.objects.get(pk=asset["id"]).status == "reserved"
        r = c.post(f"{ASSETS}{asset['id']}/release/", {}, format="json")
        assert r.status_code == 200, r.content
        assert HospitalityAsset.objects.get(pk=asset["id"]).status == "available"


class TestFrontDesk:
    def test_boards_show_arrivals_in_house_and_departures(self, staff):
        c = _client(staff)
        contact = _contact(c, "Board Guest")
        c.post(f"{CONTACTS}{contact['id']}/verify/", {
            "doc_type": "Passport", "doc_number": "P999",
        }, format="json")
        asset = _asset(c, "Room 301")
        now = timezone.now()
        booking = _booking(c, contact["id"], asset["id"], now - timedelta(hours=1), now + timedelta(hours=1))
        c.post(f"{BOOKINGS}{booking['id']}/confirm/", {}, format="json")

        r = c.get("/api/hospitality/frontdesk/")
        assert r.status_code == 200, r.content
        assert [row["id"] for row in r.data["arrivals"]] == [booking["id"]]
        assert r.data["in_house"] == []

        c.post(f"{BOOKINGS}{booking['id']}/checkin/", {}, format="json")
        r = c.get("/api/hospitality/frontdesk/")
        assert [row["id"] for row in r.data["in_house"]] == [booking["id"]]
        assert [row["id"] for row in r.data["departures"]] == [booking["id"]]

        r = c.get("/api/hospitality/summary/")
        assert r.data["in_house"] == 1
        assert r.data["assets_occupied"] == 1
        assert r.data["occupancy_percent"] == 100.0


class TestConcurrentConfirm(TransactionTestCase):
    """Two simultaneous confirmations of the same booking cannot both reserve."""

    def test_concurrent_confirm_only_one_succeeds(self):
        from hospitality import services
        from hospitality.models import HospitalityAsset, Contact, Booking

        user = _user("concurrency", "instructor")
        contact = Contact.objects.create(full_name="Conc Guest", email="conc@example.com")
        asset = HospitalityAsset.objects.create(name="Conc Room", category="room", status="available")
        start = timezone.now() + timedelta(days=1)
        end = start + timedelta(days=2)
        booking = services.create_booking(
            contact=contact, asset=asset, checkin_window_start=start,
            checkin_window_end=end, actor=user,
        )
        assert booking.stage == "pending"

        results = []
        barrier = threading.Barrier(2)

        def worker():
            barrier.wait()
            try:
                services.confirm_booking(booking, user)
                results.append("ok")
            except Exception as exc:  # noqa: BLE001
                results.append(str(exc))
            finally:
                from django.db import connection
                connection.close()

        t1 = threading.Thread(target=worker)
        t2 = threading.Thread(target=worker)
        t1.start()
        t2.start()
        t1.join()
        t2.join()

        self.assertEqual(results.count("ok"), 1, results)
        booking.refresh_from_db()
        self.assertEqual(booking.stage, "confirmed")
        asset.refresh_from_db()
        self.assertEqual(asset.status, "reserved")


