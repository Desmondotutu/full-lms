from __future__ import annotations

import csv
import io
from decimal import Decimal

from django.conf import settings as _settings
from django.db import transaction
from django.utils import timezone

from inventory.models import (
    Product,
    PurchaseOrder,
    PurchaseOrderLine,
    StockLedgerEntry,
    Supplier,
)


def _audit(action, target_type, target_id, actor, **metadata):
    try:
        from core_platform.audit import AuditLogger

        AuditLogger().log(
            actor=actor,
            action=action,
            target_type=target_type,
            target_id=target_id,
            metadata=metadata,
        )
    except Exception:
        pass


def _lock_product(product):
    return Product.objects.select_for_update().get(pk=product.pk)


def _idempotent(key):
    if not key:
        return None
    return StockLedgerEntry.objects.filter(idempotency_key=key).first()


def post_receipt(
    product,
    *,
    quantity,
    unit_cost,
    reference="",
    notes="",
    actor=None,
    idempotency_key=None,
    txn_type="receipt",
):
    if quantity <= 0:
        raise ValueError("Receipt quantity must be positive.")
    unit_cost = Decimal(str(unit_cost))
    if unit_cost < 0:
        raise ValueError("Unit cost cannot be negative.")
    with transaction.atomic():
        product = _lock_product(product)
        existing = _idempotent(idempotency_key)
        if existing is not None:
            return existing
        if not product.is_active:
            raise ValueError("This product is not active.")
        qty_before = product.current_stock
        qty_after = qty_before + quantity
        # Moving-average cost.
        if qty_after > 0:
            total_value = Decimal(qty_before) * product.moving_avg_cost + Decimal(
                quantity
            ) * Decimal(str(unit_cost))
            product.moving_avg_cost = (total_value / Decimal(qty_after)).quantize(Decimal("0.01"))
        product.current_stock = qty_after
        product.save(update_fields=["current_stock", "moving_avg_cost", "updated_at"])
        entry = StockLedgerEntry.objects.create(
            product=product,
            txn_type=txn_type,
            quantity=quantity,
            qty_before=qty_before,
            qty_after=qty_after,
            unit_cost=unit_cost,
            reference=reference,
            notes=notes,
            idempotency_key=idempotency_key,
            created_by=actor,
        )
        action = (
            "inventory.purchase_posted" if txn_type == "purchase" else "inventory.receipt_posted"
        )
    _audit(
        action,
        "stock_ledger_entry",
        entry.id,
        actor,
        product=product.sku,
        quantity=quantity,
    )
    return entry


def post_issue(
    product,
    *,
    quantity,
    recipient=None,
    purpose="",
    reference="",
    notes="",
    actor=None,
    idempotency_key=None,
):
    if quantity <= 0:
        raise ValueError("Issue quantity must be positive.")
    with transaction.atomic():
        product = _lock_product(product)
        existing = _idempotent(idempotency_key)
        if existing is not None:
            return existing
        if not product.is_active:
            raise ValueError("This product is not active.")
        qty_before = product.current_stock
        qty_after = qty_before - quantity
        if qty_after < 0:
            raise ValueError("Insufficient stock for this issue.")
        unit_cost = product.moving_avg_cost
        product.current_stock = qty_after
        product.save(update_fields=["current_stock", "updated_at"])
        entry = StockLedgerEntry.objects.create(
            product=product,
            txn_type="issue",
            quantity=-quantity,
            qty_before=qty_before,
            qty_after=qty_after,
            unit_cost=unit_cost,
            reference=reference,
            notes=notes,
            recipient=recipient,
            purpose=purpose,
            idempotency_key=idempotency_key,
            created_by=actor,
        )
    _audit(
        "inventory.issue_posted",
        "stock_ledger_entry",
        entry.id,
        actor,
        product=product.sku,
        quantity=quantity,
        recipient=getattr(recipient, "id", None),
    )
    return entry


def post_adjustment(
    product,
    *,
    quantity,
    reason="",
    reference="",
    notes="",
    actor=None,
    idempotency_key=None,
):
    # quantity may be positive or negative.
    if quantity == 0:
        raise ValueError("Adjustment quantity cannot be zero.")
    with transaction.atomic():
        product = _lock_product(product)
        existing = _idempotent(idempotency_key)
        if existing is not None:
            return existing
        if not product.is_active:
            raise ValueError("This product is not active.")
        qty_before = product.current_stock
        qty_after = qty_before + quantity
        if qty_after < 0:
            raise ValueError("Adjustment would make stock negative.")
        unit_cost = product.moving_avg_cost
        product.current_stock = qty_after
        product.save(update_fields=["current_stock", "updated_at"])
        entry = StockLedgerEntry.objects.create(
            product=product,
            txn_type="adjustment",
            quantity=quantity,
            qty_before=qty_before,
            qty_after=qty_after,
            unit_cost=unit_cost,
            reference=reference,
            notes=(reason or notes),
            idempotency_key=idempotency_key,
            created_by=actor,
        )
    _audit(
        "inventory.adjustment_posted",
        "stock_ledger_entry",
        entry.id,
        actor,
        product=product.sku,
        quantity=quantity,
    )
    return entry


def reverse_entry(entry, *, reason="", actor=None, idempotency_key=None):
    if entry.txn_type == "reversal":
        raise ValueError("A reversal cannot be reversed.")
    with transaction.atomic():
        product = _lock_product(entry.product)
        existing = _idempotent(idempotency_key)
        if existing is not None:
            return existing
        if entry.reversals.exists():
            raise ValueError("This entry has already been reversed.")
        qty_before = product.current_stock
        qty_after = qty_before - entry.quantity
        if qty_after < 0:
            raise ValueError("Reversal would make stock negative.")
        product.current_stock = qty_after
        product.save(update_fields=["current_stock", "updated_at"])
        reversal = StockLedgerEntry.objects.create(
            product=product,
            txn_type="reversal",
            quantity=-entry.quantity,
            qty_before=qty_before,
            qty_after=qty_after,
            unit_cost=entry.unit_cost,
            reference=entry.reference,
            notes=reason or f"Reversal of entry {entry.id}",
            reversed_entry=entry,
            idempotency_key=idempotency_key,
            created_by=actor,
        )
    _audit(
        "inventory.entry_reversed",
        "stock_ledger_entry",
        reversal.id,
        actor,
        original_entry=entry.id,
    )
    return reversal



def create_supplier(*, name, actor=None, **fields):
    name = (name or "").strip()
    if not name:
        raise ValueError("Supplier name is required.")
    supplier = Supplier.objects.create(name=name, **fields)
    _audit(
        "inventory.supplier_created",
        "supplier",
        supplier.id,
        actor,
        name=supplier.name,
    )
    return supplier


def create_purchase_order(*, supplier, lines, actor=None, notes=""):
    """lines: list of {product, qty_ordered, unit_cost, tax_rate}."""
    if not lines:
        raise ValueError("A purchase order needs at least one line.")
    with transaction.atomic():
        po = PurchaseOrder.objects.create(
            supplier=supplier,
            notes=notes,
            created_by=actor,
            total=Decimal("0.00"),
        )
        replace_purchase_order_lines(po, lines)
    _audit(
        "inventory.po_created",
        "purchase_order",
        po.id,
        actor,
        supplier=supplier.name,
        lines=len(lines),
    )
    return po


def submit_purchase_order(po, actor):
    with transaction.atomic():
        po = PurchaseOrder.objects.select_for_update().get(pk=po.pk)
        if po.status != "draft":
            raise ValueError("Only a draft PO can be submitted.")
        po.status = "submitted"
        po.save(update_fields=["status", "updated_at"])
    _audit("inventory.po_submitted", "purchase_order", po.id, actor)
    return po


def approve_purchase_order(po, actor):
    with transaction.atomic():
        po = PurchaseOrder.objects.select_for_update().get(pk=po.pk)
        if po.status != "submitted":
            raise ValueError("Only a submitted PO can be approved.")
        if po.created_by_id is not None and po.created_by_id == getattr(actor, "id", None):
            raise ValueError("Segregation of duties: creator cannot approve their own PO.")
        threshold = getattr(_settings, "INVENTORY_PO_ESCALATION_THRESHOLD_XAF", None)
        if threshold and po.total > Decimal(str(threshold)):
            role = getattr(actor, "role", "")
            if role not in ("institution_admin", "platform_admin"):
                raise ValueError(
                    "PO exceeds the escalation threshold; Accountable Manager approval is required."
                )
        po.status = "approved"
        po.approved_by = actor
        po.approved_at = timezone.now()
        po.save(update_fields=["status", "approved_by", "approved_at", "updated_at"])
    _audit("inventory.po_approved", "purchase_order", po.id, actor)
    return po


def receive_purchase_order(po, *, lines=None, actor=None, idempotency_key=None):
    """lines: list of {line_id, quantity}. If None, receive full remaining per line."""
    with transaction.atomic():
        po = PurchaseOrder.objects.select_for_update().get(pk=po.pk)
        if idempotency_key and po.receive_idempotency_key == idempotency_key:
            return po
        if po.status not in ("approved", "partially_received"):
            raise ValueError("Only an approved or partially received PO can be received.")
        po_lines = list(po.lines.select_related("product").all())
        # None means "receive the full remaining quantity on every line".
        # An explicit empty list means "receive nothing".
        receive_map = (
            None
            if lines is None
            else {int(line["line_id"]): int(line["quantity"]) for line in lines}
        )
        for pl in po_lines:
            if receive_map is None:
                qty = pl.qty_ordered - pl.qty_received
            else:
                qty = receive_map.get(pl.id, 0)
            if qty <= 0:
                continue
            remaining = pl.qty_ordered - pl.qty_received
            if qty > remaining:
                raise ValueError(
                    f"Over-receiving rejected for {pl.product.sku}: {qty} > {remaining} remaining."
                )
            idem = f"po-{po.id}-line-{pl.id}-recv-{pl.qty_received + qty}"
            post_receipt(
                pl.product,
                quantity=qty,
                unit_cost=pl.unit_cost,
                reference=po.po_no,
                notes=f"PO {po.po_no}",
                actor=actor,
                idempotency_key=idem,
                txn_type="purchase",
            )
            pl.qty_received += qty
            pl.save(update_fields=["qty_received"])
        # Update PO status.
        all_received = all(pl.qty_received >= pl.qty_ordered for pl in po.lines.all())
        any_received = any(pl.qty_received > 0 for pl in po.lines.all())
        if all_received:
            po.status = "received"
        elif any_received:
            po.status = "partially_received"
        if idempotency_key:
            po.receive_idempotency_key = idempotency_key
        po.save(update_fields=["status", "receive_idempotency_key", "updated_at"])
    _audit("inventory.po_received", "purchase_order", po.id, actor)
    return po


def replace_purchase_order_lines(po, lines):
    """Replace all lines of a draft PO. Returns the updated PO."""
    if not lines:
        raise ValueError("A purchase order needs at least one line.")
    with transaction.atomic():
        po = PurchaseOrder.objects.select_for_update().get(pk=po.pk)
        po.lines.all().delete()
        total = Decimal("0.00")
        for line in lines:
            qty = int(line.get("qty_ordered", line.get("qty", 1)))
            if qty <= 0:
                raise ValueError("Ordered quantity must be positive.")
            cost = Decimal(str(line.get("unit_cost", "0.00")))
            tax = Decimal(str(line.get("tax_rate", "0.00")))
            line_total = (
                Decimal(qty) * cost * (Decimal("1") + tax / Decimal("100"))
            ).quantize(Decimal("0.01"))
            product = line.get("product")
            if isinstance(product, int):
                product = Product.objects.get(pk=product)
            PurchaseOrderLine.objects.create(
                po=po,
                product=product,
                qty_ordered=qty,
                unit_cost=cost,
                tax_rate=tax,
                line_total=line_total,
            )
            total += line_total
        po.total = total.quantize(Decimal("0.01"))
        po.save(update_fields=["total", "updated_at"])
    return po


def cancel_purchase_order(po, actor, reason=""):
    with transaction.atomic():
        po = PurchaseOrder.objects.select_for_update().get(pk=po.pk)
        if po.status in ("received", "cancelled"):
            raise ValueError("Cannot cancel a received or already cancelled PO.")
        po.status = "cancelled"
        po.cancelled_at = timezone.now()
        po.cancel_reason = reason
        po.save(update_fields=["status", "cancelled_at", "cancel_reason", "updated_at"])
    _audit("inventory.po_cancelled", "purchase_order", po.id, actor, reason=reason)
    return po


def import_products_csv(file_obj, *, actor=None, dry_run=False):
    """Import products from a CSV file. Returns dict with counts and errors."""
    file_obj.seek(0)
    raw = file_obj.read()
    file_obj.seek(0)
    if isinstance(raw, (bytes, bytearray)):
        content = raw.decode("utf-8-sig")
    else:
        content = raw

    reader = csv.DictReader(io.StringIO(content))
    total = 0
    created = 0
    errors = []
    seen_skus: set[str] = set()
    for i, raw in enumerate(reader, start=2):
        total += 1
        sku = (raw.get("sku") or "").strip()
        name = (raw.get("name") or "").strip()
        if not sku or not name:
            errors.append({"row": i, "error": "sku and name are required"})
            continue
        if sku in seen_skus:
            errors.append({"row": i, "sku": sku, "error": "duplicate sku"})
            continue
        seen_skus.add(sku)
        if Product.objects.filter(sku=sku).exists():
            errors.append({"row": i, "sku": sku, "error": "duplicate sku"})
            continue
        category = (raw.get("category") or "other").strip() or "other"
        unit = (raw.get("unit") or "each").strip() or "each"
        try:
            reorder_point = int(raw.get("reorder_point") or 0)
        except ValueError:
            reorder_point = 0
        notes = (raw.get("notes") or "").strip()
        # Run the same checks for preview and commit.
        valid_category = category in {c[0] for c in Product.CATEGORY_CHOICES}
        valid_unit = unit in {u[0] for u in Product.UNIT_CHOICES}
        if not valid_category:
            errors.append({"row": i, "sku": sku, "error": "invalid category"})
            continue
        if not valid_unit:
            errors.append({"row": i, "sku": sku, "error": "invalid unit"})
            continue
        if reorder_point < 0:
            errors.append({"row": i, "sku": sku, "error": "reorder_point cannot be negative"})
            continue
        if dry_run:
            # Valid row; do not write.
            created += 1
            continue
        try:
            Product.objects.create(
                sku=sku,
                name=name,
                category=category,
                unit=unit,
                reorder_point=reorder_point,
                notes=notes,
            )
            created += 1
        except Exception as exc:  # noqa: BLE001
            errors.append({"row": i, "sku": sku, "error": str(exc)})
    if not dry_run:
        _audit(
            "inventory.products_imported",
            "product",
            None,
            actor,
            total=total,
            created=created,
            errors=len(errors),
        )
    return {
        "total_rows": total,
        "success_count": created,
        "error_count": len(errors),
        "errors": errors,
    }
