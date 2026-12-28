"""Phase 7 Inventory tests."""
import uuid

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from rest_framework.test import APIClient

from accounts.models.custom_user import CustomUser
from inventory.models import Product

TEST_DOMAIN = "test.localhost"
TEST_PASSWORD = "Phase7Test123!"


def _user(prefix, role):
    suffix = uuid.uuid4().hex[:8]
    return CustomUser.objects.create_user(
        email=f"{prefix}_{suffix}@aviatolms.com",
        password=TEST_PASSWORD,
        first_name=prefix.title(),
        last_name="Tester",
        role=role,
        is_active=True,
    )


def _client(user):
    c = APIClient(SERVER_NAME=TEST_DOMAIN)
    c.force_authenticate(user)
    return c


@pytest.fixture
def staff(db):
    # Inventory is admin-only since 28 Dec 2026 (inventory.manage).
    return _user("invstaff", "institution_admin")


@pytest.fixture
def student(db):
    return _user("invstudent", "student")


PRODUCTS = "/api/inventory/products/"
LEDGER = "/api/inventory/ledger/"


def _product(c, sku="SKU-1", name="Oil filter", **extra):
    r = c.post(PRODUCTS, {"sku": sku, "name": name, "category": "spare",
                          "unit": "each", "reorder_point": 2, **extra}, format="json")
    assert r.status_code == 201, r.content
    return r.data


class TestAccess:
    def test_student_refused(self, staff, student):
        s = _client(student)
        assert s.get(PRODUCTS).status_code == 403
        assert s.get(LEDGER).status_code == 403

    def test_staff_can_create_product(self, staff):
        c = _client(staff)
        p = _product(c)
        assert p["sku"] == "SKU-1"
        assert p["current_stock"] == 0


class TestReceiptAndStock:
    def test_receipt_increases_stock_and_sets_avg_cost(self, staff):
        c = _client(staff)
        p = _product(c)
        r = c.post(f"{PRODUCTS}{p['id']}/receipt/", {
            "quantity": 10, "unit_cost": "5.00", "reference": "PO-1",
        }, format="json")
        assert r.status_code == 201, r.content
        assert r.data["txn_type"] == "receipt"
        assert r.data["qty_before"] == 0
        assert r.data["qty_after"] == 10
        assert r.data["quantity"] == 10

        r = c.get(f"{PRODUCTS}{p['id']}/")
        assert r.data["current_stock"] == 10
        assert r.data["moving_avg_cost"] == "5.00"

    def test_receipt_moving_average(self, staff):
        c = _client(staff)
        p = _product(c)
        c.post(f"{PRODUCTS}{p['id']}/receipt/", {"quantity": 10, "unit_cost": "5.00"}, format="json")
        c.post(f"{PRODUCTS}{p['id']}/receipt/", {"quantity": 10, "unit_cost": "7.00"}, format="json")
        r = c.get(f"{PRODUCTS}{p['id']}/")
        assert r.data["current_stock"] == 20
        assert r.data["moving_avg_cost"] == "6.00"

    def test_receipt_rejects_non_positive(self, staff):
        c = _client(staff)
        p = _product(c)
        r = c.post(f"{PRODUCTS}{p['id']}/receipt/", {"quantity": 0, "unit_cost": "5.00"}, format="json")
        assert r.status_code == 400


class TestIssue:
    def test_issue_decreases_stock(self, staff):
        c = _client(staff)
        p = _product(c)
        c.post(f"{PRODUCTS}{p['id']}/receipt/", {"quantity": 10, "unit_cost": "5.00"}, format="json")
        r = c.post(f"{PRODUCTS}{p['id']}/issue/", {
            "quantity": 3, "purpose": "Maintenance", "recipient": None,
        }, format="json")
        assert r.status_code == 201, r.content
        assert r.data["txn_type"] == "issue"
        assert r.data["quantity"] == -3
        assert r.data["qty_before"] == 10
        assert r.data["qty_after"] == 7
        r = c.get(f"{PRODUCTS}{p['id']}/")
        assert r.data["current_stock"] == 7

    def test_issue_rejects_insufficient_stock(self, staff):
        c = _client(staff)
        p = _product(c)
        c.post(f"{PRODUCTS}{p['id']}/receipt/", {"quantity": 2, "unit_cost": "5.00"}, format="json")
        r = c.post(f"{PRODUCTS}{p['id']}/issue/", {"quantity": 5}, format="json")
        assert r.status_code == 400

    def test_issue_records_recipient_and_purpose(self, staff):
        c = _client(staff)
        student = _user("recipient", "student")
        p = _product(c)
        c.post(f"{PRODUCTS}{p['id']}/receipt/", {"quantity": 5, "unit_cost": "5.00"}, format="json")
        r = c.post(f"{PRODUCTS}{p['id']}/issue/", {
            "quantity": 1, "recipient": student.id, "purpose": "Line maintenance",
        }, format="json")
        assert r.status_code == 201, r.content
        assert r.data["recipient"] == student.id
        assert r.data["purpose"] == "Line maintenance"


class TestAdjustmentAndReversal:
    def test_adjustment_changes_stock(self, staff):
        c = _client(staff)
        p = _product(c)
        c.post(f"{PRODUCTS}{p['id']}/receipt/", {"quantity": 10, "unit_cost": "5.00"}, format="json")
        r = c.post(f"{PRODUCTS}{p['id']}/adjust/", {
            "quantity": -2, "reason": "Damaged",
        }, format="json")
        assert r.status_code == 201, r.content
        assert r.data["txn_type"] == "adjustment"
        assert r.data["qty_after"] == 8
        r = c.get(f"{PRODUCTS}{p['id']}/")
        assert r.data["current_stock"] == 8

    def test_reversal_restores_stock(self, staff):
        c = _client(staff)
        p = _product(c)
        r = c.post(f"{PRODUCTS}{p['id']}/receipt/", {"quantity": 10, "unit_cost": "5.00"}, format="json")
        entry_id = r.data["id"]
        r = c.post(f"{LEDGER}{entry_id}/reverse/", {"reason": "Wrong PO"}, format="json")
        assert r.status_code == 201, r.content
        assert r.data["txn_type"] == "reversal"
        assert r.data["quantity"] == -10
        r = c.get(f"{PRODUCTS}{p['id']}/")
        assert r.data["current_stock"] == 0

    def test_double_reversal_rejected(self, staff):
        c = _client(staff)
        p = _product(c)
        r = c.post(f"{PRODUCTS}{p['id']}/receipt/", {"quantity": 5, "unit_cost": "5.00"}, format="json")
        entry_id = r.data["id"]
        c.post(f"{LEDGER}{entry_id}/reverse/", {}, format="json")
        r = c.post(f"{LEDGER}{entry_id}/reverse/", {}, format="json")
        assert r.status_code == 400


class TestIdempotency:
    def test_idempotent_receipt_returns_same_entry(self, staff):
        c = _client(staff)
        p = _product(c)
        key = str(uuid.uuid4())
        r1 = c.post(f"{PRODUCTS}{p['id']}/receipt/", {
            "quantity": 4, "unit_cost": "3.00", "idempotency_key": key,
        }, format="json")
        r2 = c.post(f"{PRODUCTS}{p['id']}/receipt/", {
            "quantity": 4, "unit_cost": "3.00", "idempotency_key": key,
        }, format="json")
        assert r1.status_code == 201
        assert r2.status_code == 201
        assert r1.data["id"] == r2.data["id"]
        r = c.get(f"{PRODUCTS}{p['id']}/")
        assert r.data["current_stock"] == 4


class TestReorderSummary:
    def test_low_stock_listed(self, staff):
        c = _client(staff)
        p = _product(c, sku="LOW-1", reorder_point=5)
        c.post(f"{PRODUCTS}{p['id']}/receipt/", {"quantity": 2, "unit_cost": "1.00"}, format="json")
        r = c.get("/api/inventory/reorder-summary/")
        assert r.status_code == 200, r.content
        rows = r.data if isinstance(r.data, list) else r.data.get("results", [])
        assert any(x["sku"] == "LOW-1" for x in rows)

    def test_zero_reorder_point_is_not_low_stock(self, staff):
        c = _client(staff)
        p = _product(c, sku="NO-RP-1", reorder_point=0)
        assert p["current_stock"] == 0
        r = c.get("/api/inventory/reorder-summary/")
        assert r.status_code == 200, r.content
        rows = r.data if isinstance(r.data, list) else r.data.get("results", [])
        assert not any(x["sku"] == "NO-RP-1" for x in rows)
        r = c.get(f"{PRODUCTS}?low_stock=true")
        rows = r.data if isinstance(r.data, list) else r.data.get("results", [])
        assert not any(x["sku"] == "NO-RP-1" for x in rows)

    def test_zero_reorder_point_with_stock_is_not_low_stock(self, staff):
        c = _client(staff)
        p = _product(c, sku="NO-RP-2", reorder_point=0)
        c.post(f"{PRODUCTS}{p['id']}/receipt/", {"quantity": 3, "unit_cost": "1.00"}, format="json")
        r = c.get("/api/inventory/reorder-summary/")
        rows = r.data if isinstance(r.data, list) else r.data.get("results", [])
        assert not any(x["sku"] == "NO-RP-2" for x in rows)


class TestImmutability:
    def test_ledger_entry_cannot_be_updated(self, staff):
        from inventory.models import StockLedgerEntry
        entry = StockLedgerEntry.objects.create(
            product=Product.objects.create(sku="IMM-1", name="Imm"),
            txn_type="adjustment", quantity=1, qty_before=0, qty_after=1,
        )
        entry.notes = "changed"
        try:
            entry.save()
            raised = False
        except ValueError:
            raised = True
        assert raised
        # Cleanup not needed; test DB rolls back.
        _ = entry
        # Remove stray product/entry via TestCase rollback automatically.


class TestImmutabilityService:
    def test_post_issue_idempotent(self, staff):
        c = _client(staff)
        p = _product(c, sku="IDP-2")
        c.post(f"{PRODUCTS}{p['id']}/receipt/", {"quantity": 10, "unit_cost": "5.00"}, format="json")
        key = "issue-key-1"
        r1 = c.post(f"{PRODUCTS}{p['id']}/issue/", {"quantity": 2, "idempotency_key": key}, format="json")
        r2 = c.post(f"{PRODUCTS}{p['id']}/issue/", {"quantity": 2, "idempotency_key": key}, format="json")
        assert r1.data["id"] == r2.data["id"]
        r = c.get(f"{PRODUCTS}{p['id']}/")
        assert r.data["current_stock"] == 8


class TestIdempotencyUnderLock:
    def test_retry_key_checked_inside_atomic_after_lock(self, staff):
        from unittest.mock import patch

        from django.db import connection

        from inventory import services

        product = Product.objects.create(sku="LOCK-1", name="Lock product")
        receipt = services.post_receipt(product, quantity=10, unit_cost="5.00")
        product.refresh_from_db()
        calls = []
        orig_idem = services._idempotent
        orig_lock = services._lock_product

        def wrapped_idem(key):
            calls.append(("idempotent", connection.in_atomic_block))
            return orig_idem(key)

        def wrapped_lock(obj):
            calls.append(("lock", connection.in_atomic_block))
            return orig_lock(obj)

        with patch.object(services, "_idempotent", side_effect=wrapped_idem), patch.object(
            services, "_lock_product", side_effect=wrapped_lock
        ):
            services.post_receipt(product, quantity=1, unit_cost="5.00", idempotency_key="k-receipt")
        assert calls[0] == ("lock", True)
        assert calls[1] == ("idempotent", True)

        # A retry with the same key returns the first entry and adds no stock.
        entry = services.post_receipt(
            product, quantity=1, unit_cost="5.00", idempotency_key="k-receipt"
        )
        product.refresh_from_db()
        assert product.current_stock == 11
        assert entry.quantity == 1

        calls.clear()
        with patch.object(services, "_idempotent", side_effect=wrapped_idem), patch.object(
            services, "_lock_product", side_effect=wrapped_lock
        ):
            services.post_issue(product, quantity=1, idempotency_key="k-issue")
        assert calls[0] == ("lock", True)
        assert calls[1] == ("idempotent", True)

        calls.clear()
        with patch.object(services, "_idempotent", side_effect=wrapped_idem), patch.object(
            services, "_lock_product", side_effect=wrapped_lock
        ):
            services.post_adjustment(product, quantity=1, idempotency_key="k-adj")
        assert calls[0] == ("lock", True)
        assert calls[1] == ("idempotent", True)

        calls.clear()
        with patch.object(services, "_idempotent", side_effect=wrapped_idem), patch.object(
            services, "_lock_product", side_effect=wrapped_lock
        ):
            services.reverse_entry(receipt, idempotency_key="k-rev")
        assert calls[0] == ("lock", True)
        assert calls[1] == ("idempotent", True)

        # Retrying the reversal returns the same reversal, not an error.
        reversal = services.reverse_entry(receipt, idempotency_key="k-rev")
        assert reversal.txn_type == "reversal"
        product.refresh_from_db()
        assert product.current_stock == 1


CSV_IMPORT = "/api/inventory/products/import_csv/"


class TestCsvImport:
    def test_valid_csv_creates_products(self, staff):
        c = _client(staff)
        csv_text = (
            "sku,name,category,unit,reorder_point,notes\n"
            "CSV-1,Filter,spare,each,2,first\n"
            "CSV-2,Bolt,spare,each,1,second\n"
        )
        upload = SimpleUploadedFile("products.csv", csv_text.encode("utf-8"), content_type="text/csv")
        r = c.post(CSV_IMPORT, {"file": upload}, format="multipart")
        assert r.status_code in (200, 201), r.content
        assert r.data["total_rows"] == 2
        assert r.data["success_count"] == 2
        assert r.data["error_count"] == 0
        r = c.get(PRODUCTS)
        rows = r.data if isinstance(r.data, list) else r.data.get("results", [])
        skus = {p["sku"] for p in rows}
        assert {"CSV-1", "CSV-2"} <= skus

    def test_missing_sku_or_name_reported(self, staff):
        c = _client(staff)
        csv_text = (
            "sku,name,category,unit,reorder_point,notes\n"
            ",NoSku,spare,each,0,\n"
            "NONAME,,spare,each,0,\n"
            "OK,Good,spare,each,0,\n"
        )
        upload = SimpleUploadedFile("products.csv", csv_text.encode("utf-8"), content_type="text/csv")
        r = c.post(CSV_IMPORT, {"file": upload}, format="multipart")
        assert r.status_code in (200, 201), r.content
        assert r.data["total_rows"] == 3
        assert r.data["success_count"] == 1
        assert r.data["error_count"] == 2
        assert any("sku and name are required" in e.get("error", "") for e in r.data["errors"])

    def test_duplicate_sku_reported(self, staff):
        c = _client(staff)
        _product(c, sku="DUP-1", name="First")
        csv_text = (
            "sku,name,category,unit,reorder_point,notes\n"
            "DUP-1,Duplicate,spare,each,0,\n"
        )
        upload = SimpleUploadedFile("products.csv", csv_text.encode("utf-8"), content_type="text/csv")
        r = c.post(CSV_IMPORT, {"file": upload}, format="multipart")
        assert r.status_code in (200, 201), r.content
        assert r.data["success_count"] == 0
        assert r.data["error_count"] == 1
        assert r.data["errors"][0].get("error") == "duplicate sku"

    def test_invalid_reorder_point_defaults_to_zero(self, staff):
        c = _client(staff)
        csv_text = (
            "sku,name,category,unit,reorder_point,notes\n"
            "BADRP,Product,spare,each,not-a-number,\n"
        )
        upload = SimpleUploadedFile("products.csv", csv_text.encode("utf-8"), content_type="text/csv")
        r = c.post(CSV_IMPORT, {"file": upload}, format="multipart")
        assert r.status_code in (200, 201), r.content
        assert r.data["success_count"] == 1
        r = c.get(PRODUCTS)
        rows = r.data if isinstance(r.data, list) else r.data.get("results", [])
        row = next(p for p in rows if p["sku"] == "BADRP")
        assert row["reorder_point"] == 0

    def test_empty_file_returns_zero_rows(self, staff):
        c = _client(staff)
        csv_text = "sku,name,category,unit,reorder_point,notes\n"
        upload = SimpleUploadedFile("empty.csv", csv_text.encode("utf-8"), content_type="text/csv")
        r = c.post(CSV_IMPORT, {"file": upload}, format="multipart")
        assert r.status_code in (200, 201), r.content
        assert r.data["total_rows"] == 0
        assert r.data["success_count"] == 0
        assert r.data["error_count"] == 0

    def test_missing_file_returns_400(self, staff):
        c = _client(staff)
        r = c.post(CSV_IMPORT, {}, format="multipart")
        assert r.status_code == 400

    def test_dry_run_does_not_create_products(self, staff):
        c = _client(staff)
        csv_text = (
            "sku,name,category,unit,reorder_point,notes\n"
            "DRY-1,Dry Product,spare,each,2,note\n"
        )
        upload = SimpleUploadedFile("dry.csv", csv_text.encode("utf-8"), content_type="text/csv")
        r = c.post(f"{CSV_IMPORT}?dry_run=true", {"file": upload}, format="multipart")
        assert r.status_code == 200, r.content
        assert r.data["total_rows"] == 1
        assert r.data["success_count"] == 1
        assert r.data["error_count"] == 0
        r = c.get(PRODUCTS)
        rows = r.data if isinstance(r.data, list) else r.data.get("results", [])
        assert not any(p["sku"] == "DRY-1" for p in rows)

    def test_dry_run_flags_duplicate_sku_within_file(self, staff):
        c = _client(staff)
        csv_text = (
            "sku,name,category,unit,reorder_point,notes\n"
            "DUPINFILE,First,spare,each,1,\n"
            "DUPINFILE,Second,spare,each,1,\n"
        )
        upload = SimpleUploadedFile("dup.csv", csv_text.encode("utf-8"), content_type="text/csv")
        r = c.post(f"{CSV_IMPORT}?dry_run=true", {"file": upload}, format="multipart")
        assert r.status_code == 200, r.content
        assert r.data["total_rows"] == 2
        assert r.data["success_count"] == 1
        assert r.data["error_count"] == 1
        assert r.data["errors"][0].get("error") == "duplicate sku"

    def test_preview_and_commit_apply_same_validation(self, staff):
        c = _client(staff)
        csv_text = (
            "sku,name,category,unit,reorder_point,notes\n"
            "BADCAT,Bad Category,widget,each,1,\n"
            "BADUNIT,Bad Unit,spare,box,1,\n"
            "BADRP,Negative,spare,each,-2,\n"
            "GOODROW,Good,spare,each,1,\n"
        )
        preview = SimpleUploadedFile("bad.csv", csv_text.encode("utf-8"), content_type="text/csv")
        r = c.post(f"{CSV_IMPORT}?dry_run=true", {"file": preview}, format="multipart")
        assert r.status_code == 200, r.content
        preview_data = r.data
        commit = SimpleUploadedFile("bad.csv", csv_text.encode("utf-8"), content_type="text/csv")
        r = c.post(CSV_IMPORT, {"file": commit}, format="multipart")
        assert r.status_code in (200, 201), r.content
        assert r.data["total_rows"] == preview_data["total_rows"] == 4
        assert r.data["success_count"] == preview_data["success_count"] == 1
        assert r.data["error_count"] == preview_data["error_count"] == 3
        assert r.data["errors"] == preview_data["errors"]
        r = c.get(PRODUCTS)
        rows = r.data if isinstance(r.data, list) else r.data.get("results", [])
        skus = {p["sku"] for p in rows}
        assert "GOODROW" in skus
        assert "BADCAT" not in skus
        assert "BADUNIT" not in skus
        assert "BADRP" not in skus


class TestProductEditDeactivate:
    def test_patch_product_updates_fields(self, staff):
        c = _client(staff)
        p = _product(c, sku="EDIT-1", name="Original")
        r = c.patch(f"{PRODUCTS}{p['id']}/", {"name": "Updated", "reorder_point": 9}, format="json")
        assert r.status_code == 200, r.content
        assert r.data["name"] == "Updated"
        assert r.data["reorder_point"] == 9

    def test_deactivate_product_sets_inactive(self, staff):
        c = _client(staff)
        p = _product(c, sku="DEACT-1", name="Active")
        r = c.patch(f"{PRODUCTS}{p['id']}/", {"is_active": False}, format="json")
        assert r.status_code == 200, r.content
        assert r.data["is_active"] is False


SUPPLIERS = "/api/inventory/suppliers/"


class TestSupplierEditDeactivate:
    def test_create_edit_deactivate_supplier(self, staff):
        c = _client(staff)
        r = c.post(SUPPLIERS, {"name": "Supplier One", "email": "one@example.com"}, format="json")
        assert r.status_code == 201, r.content
        sid = r.data["id"]
        r = c.patch(f"{SUPPLIERS}{sid}/", {"name": "Supplier Renamed", "is_active": False}, format="json")
        assert r.status_code == 200, r.content
        assert r.data["name"] == "Supplier Renamed"
        assert r.data["is_active"] is False
