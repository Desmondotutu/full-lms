"""Suppliers and purchase-order lifecycle (smoke)."""
import uuid

import pytest
from rest_framework.test import APIClient

from accounts.models.custom_user import CustomUser

TEST_DOMAIN = "test.localhost"
TEST_PASSWORD = "PoSmoke123!"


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
    return _user("pstaff", "institution_admin")


@pytest.fixture
def other_staff(db):
    return _user("pstaff2", "institution_admin")


def test_po_lifecycle_and_sod(staff, other_staff):
    c = _client(staff)
    r = c.post("/api/inventory/suppliers/", {"name": "Acme Supplies"}, format="json")
    assert r.status_code == 201
    supplier_id = r.data["id"]

    r = c.post("/api/inventory/products/", {
        "sku": "POSKU-1", "name": "Filter", "category": "spare",
        "unit": "each", "reorder_point": 2,
    }, format="json")
    assert r.status_code == 201
    product_id = r.data["id"]

    r = c.post("/api/inventory/purchase-orders/", {
        "supplier": supplier_id,
        "lines": [{"product": product_id, "qty_ordered": 5, "unit_cost": "4.00"}],
        "notes": "test",
    }, format="json")
    assert r.status_code == 201
    po_id = r.data["id"]
    assert r.data["status"] == "draft"
    assert r.data["po_no"].startswith("PO-")

    r = c.post(f"/api/inventory/purchase-orders/{po_id}/submit/", {}, format="json")
    assert r.status_code == 200
    assert r.data["status"] == "submitted"

    # creator cannot approve own PO (SOD)
    r = c.post(f"/api/inventory/purchase-orders/{po_id}/approve/", {}, format="json")
    assert r.status_code == 400

    c2 = _client(other_staff)
    r = c2.post(f"/api/inventory/purchase-orders/{po_id}/approve/", {}, format="json")
    assert r.status_code == 200
    assert r.data["status"] == "approved"

    r = c2.post(f"/api/inventory/purchase-orders/{po_id}/receive/", {}, format="json")
    assert r.status_code == 200
    assert r.data["status"] == "received"

    r = c.get(f"/api/inventory/products/{product_id}/")
    assert r.data["current_stock"] == 5

    r = c.get("/api/inventory/ledger/", {"product": product_id})
    rows = r.data if isinstance(r.data, list) else r.data.get("results", [])
    assert any(e["txn_type"] == "purchase" for e in rows)


def test_cancel_and_overreceive(staff, other_staff):
    c = _client(staff)
    r = c.post("/api/inventory/suppliers/", {"name": "Beta"}, format="json")
    supplier_id = r.data["id"]
    r = c.post("/api/inventory/products/", {
        "sku": "POSKU-2", "name": "Bolt", "category": "spare",
        "unit": "each", "reorder_point": 1,
    }, format="json")
    product_id = r.data["id"]

    r = c.post("/api/inventory/purchase-orders/", {
        "supplier": supplier_id,
        "lines": [{"product": product_id, "qty_ordered": 2, "unit_cost": "2.00"}],
    }, format="json")
    po_id = r.data["id"]
    r = c.post(f"/api/inventory/purchase-orders/{po_id}/cancel/", {"reason": "no need"}, format="json")
    assert r.status_code == 200
    assert r.data["status"] == "cancelled"

    r = c.post("/api/inventory/purchase-orders/", {
        "supplier": supplier_id,
        "lines": [{"product": product_id, "qty_ordered": 2, "unit_cost": "2.00"}],
    }, format="json")
    po_id = r.data["id"]
    c.post(f"/api/inventory/purchase-orders/{po_id}/submit/", {}, format="json")
    c2 = _client(other_staff)
    c2.post(f"/api/inventory/purchase-orders/{po_id}/approve/", {}, format="json")

    # partial receive 1
    line_id = None
    r = c2.get(f"/api/inventory/purchase-orders/{po_id}/")
    line_id = r.data["lines"][0]["id"]
    r = c2.post(f"/api/inventory/purchase-orders/{po_id}/receive/", {
        "lines": [{"line_id": line_id, "quantity": 1}],
    }, format="json")
    assert r.status_code == 200
    assert r.data["status"] == "partially_received"

    # over-receive rejected
    r = c2.post(f"/api/inventory/purchase-orders/{po_id}/receive/", {
        "lines": [{"line_id": line_id, "quantity": 5}],
    }, format="json")
    assert r.status_code == 400

    # receive remaining
    r = c2.post(f"/api/inventory/purchase-orders/{po_id}/receive/", {}, format="json")
    assert r.status_code == 200
    assert r.data["status"] == "received"

    # received PO cannot be received again
    r = c2.post(f"/api/inventory/purchase-orders/{po_id}/receive/", {}, format="json")
    assert r.status_code == 400


def test_empty_lines_receive_does_nothing(staff, other_staff):
    c = _client(staff)
    r = c.post("/api/inventory/suppliers/", {"name": "Empty Receive Supplier"}, format="json")
    supplier_id = r.data["id"]
    r = c.post("/api/inventory/products/", {
        "sku": "EMPTY-RECV-1", "name": "Filter", "category": "spare",
        "unit": "each", "reorder_point": 1,
    }, format="json")
    product_id = r.data["id"]

    r = c.post("/api/inventory/purchase-orders/", {
        "supplier": supplier_id,
        "lines": [{"product": product_id, "qty_ordered": 3, "unit_cost": "4.00"}],
    }, format="json")
    po_id = r.data["id"]
    r = c.post(f"/api/inventory/purchase-orders/{po_id}/submit/", {}, format="json")
    assert r.status_code == 200

    c2 = _client(other_staff)
    r = c2.post(f"/api/inventory/purchase-orders/{po_id}/approve/", {}, format="json")
    assert r.status_code == 200

    # An explicit empty list receives nothing and leaves the PO approved.
    r = c2.post(f"/api/inventory/purchase-orders/{po_id}/receive/", {
        "lines": [],
    }, format="json")
    assert r.status_code == 200, r.content
    assert r.data["status"] == "approved"
    assert r.data["lines"][0]["qty_received"] == 0

    r = c.get(f"/api/inventory/products/{product_id}/")
    assert r.data["current_stock"] == 0
    r = c.get("/api/inventory/ledger/", {"product": product_id})
    rows = r.data if isinstance(r.data, list) else r.data.get("results", [])
    assert not any(e["txn_type"] == "purchase" for e in rows)

    # The PO can still be received afterwards.
    r = c2.get(f"/api/inventory/purchase-orders/{po_id}/")
    line_id = r.data["lines"][0]["id"]
    r = c2.post(f"/api/inventory/purchase-orders/{po_id}/receive/", {
        "lines": [{"line_id": line_id, "quantity": 2}],
    }, format="json")
    assert r.status_code == 200, r.content
    assert r.data["status"] == "partially_received"
    assert r.data["lines"][0]["qty_received"] == 2


def test_draft_po_edit_and_line_deletion(staff, other_staff):
    c = _client(staff)
    r = c.post("/api/inventory/suppliers/", {"name": "Edit Supplier"}, format="json")
    supplier_id = r.data["id"]
    r = c.post("/api/inventory/products/", {
        "sku": "EDITPO-1", "name": "Filter", "category": "spare",
        "unit": "each", "reorder_point": 2,
    }, format="json")
    product_id = r.data["id"]
    r = c.post("/api/inventory/products/", {
        "sku": "EDITPO-2", "name": "Bolt", "category": "spare",
        "unit": "each", "reorder_point": 1,
    }, format="json")
    product2_id = r.data["id"]

    r = c.post("/api/inventory/purchase-orders/", {
        "supplier": supplier_id,
        "lines": [
            {"product": product_id, "qty_ordered": 5, "unit_cost": "4.00"},
            {"product": product2_id, "qty_ordered": 3, "unit_cost": "2.00"},
        ],
        "notes": "draft",
    }, format="json")
    assert r.status_code == 201
    po_id = r.data["id"]
    assert len(r.data["lines"]) == 2

    # Edit draft: update notes and delete one line.
    r = c.patch(f"/api/inventory/purchase-orders/{po_id}/", {
        "notes": "edited",
        "lines": [{"product": product_id, "qty_ordered": 7, "unit_cost": "4.50"}],
    }, format="json")
    assert r.status_code == 200, r.content
    assert r.data["notes"] == "edited"
    assert len(r.data["lines"]) == 1
    assert r.data["lines"][0]["qty_ordered"] == 7


def test_idempotent_receive(staff, other_staff):
    c = _client(staff)
    r = c.post("/api/inventory/suppliers/", {"name": "Idem Supplier"}, format="json")
    supplier_id = r.data["id"]
    r = c.post("/api/inventory/products/", {
        "sku": "IDEMPO-1", "name": "Filter", "category": "spare",
        "unit": "each", "reorder_point": 2,
    }, format="json")
    product_id = r.data["id"]

    r = c.post("/api/inventory/purchase-orders/", {
        "supplier": supplier_id,
        "lines": [{"product": product_id, "qty_ordered": 4, "unit_cost": "3.00"}],
    }, format="json")
    po_id = r.data["id"]
    c.post(f"/api/inventory/purchase-orders/{po_id}/submit/", {}, format="json")
    c2 = _client(other_staff)
    c2.post(f"/api/inventory/purchase-orders/{po_id}/approve/", {}, format="json")

    key = "po-receive-key-1"
    r1 = c2.post(f"/api/inventory/purchase-orders/{po_id}/receive/", {
        "idempotency_key": key,
    }, format="json")
    r2 = c2.post(f"/api/inventory/purchase-orders/{po_id}/receive/", {
        "idempotency_key": key,
    }, format="json")
    assert r1.status_code == 200, r1.content
    assert r2.status_code == 200, r2.content
    assert r1.data["status"] == "received"
    assert r2.data["status"] == "received"

    r = c.get(f"/api/inventory/products/{product_id}/")
    assert r.data["current_stock"] == 4
