from __future__ import annotations

from decimal import Decimal

from django.conf import settings
from django.db import models


class Product(models.Model):
    CATEGORY_CHOICES = [
        ("spare", "Spare part"),
        ("consumable", "Consumable"),
        ("tool", "Tool"),
        ("equipment", "Equipment"),
        ("other", "Other"),
    ]
    UNIT_CHOICES = [
        ("each", "Each"),
        ("litre", "Litre"),
        ("kg", "Kilogram"),
        ("metre", "Metre"),
        ("set", "Set"),
    ]

    sku = models.CharField(max_length=64, unique=True)
    name = models.CharField(max_length=200)
    category = models.CharField(
        max_length=20,
        choices=CATEGORY_CHOICES,
        default="other",
    )
    unit = models.CharField(max_length=12, choices=UNIT_CHOICES, default="each")
    reorder_point = models.PositiveIntegerField(default=0)
    current_stock = models.IntegerField(default=0)
    moving_avg_cost = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=Decimal("0.00"),
    )
    is_active = models.BooleanField(default=True)
    notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "inventory_product"
        ordering = ["sku", "id"]

    def __str__(self):
        return f"{self.sku} — {self.name}"

    def clean(self):
        if not (self.sku or "").strip():
            raise ValueError("SKU is required.")
        if not (self.name or "").strip():
            raise ValueError("Name is required.")
        if self.reorder_point < 0:
            raise ValueError("Reorder point cannot be negative.")


class StockLedgerEntry(models.Model):
    TXN_TYPE_CHOICES = [
        ("receipt", "Receipt"),
        ("purchase", "Purchase"),
        ("issue", "Internal issue"),
        ("adjustment", "Adjustment"),
        ("reversal", "Reversal"),
    ]

    product = models.ForeignKey(
        Product,
        on_delete=models.PROTECT,
        related_name="ledger_entries",
    )
    txn_type = models.CharField(max_length=12, choices=TXN_TYPE_CHOICES)
    quantity = models.IntegerField(help_text="Signed change in stock.")
    qty_before = models.IntegerField()
    qty_after = models.IntegerField()
    unit_cost = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0.00"))
    reference = models.CharField(max_length=120, blank=True)
    notes = models.TextField(blank=True)
    recipient = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="inventory_issues_received",
    )
    purpose = models.CharField(max_length=200, blank=True)
    idempotency_key = models.CharField(max_length=120, blank=True, null=True, unique=True)
    reversed_entry = models.ForeignKey(
        "self",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="reversals",
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="inventory_ledger_created",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "inventory_stock_ledger"
        ordering = ["-created_at", "-id"]
        indexes = [
            models.Index(fields=["product", "-created_at"]),
            models.Index(fields=["txn_type"]),
        ]

    def __str__(self):
        return f"{self.product.sku} {self.txn_type} {self.quantity:+d}"

    def save(self, *args, **kwargs):
        # Ledger rows are immutable: only allow creation.
        if self.pk is not None:
            raise ValueError("Stock ledger entries are immutable.")
        super().save(*args, **kwargs)


class Supplier(models.Model):
    name = models.CharField(max_length=200)
    contact = models.CharField(max_length=200, blank=True)
    email = models.EmailField(blank=True)
    phone = models.CharField(max_length=40, blank=True)
    address = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)
    notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "inventory_supplier"
        ordering = ["name", "id"]

    def __str__(self):
        return self.name

    def clean(self):
        if not (self.name or "").strip():
            raise ValueError("Supplier name is required.")


class PurchaseOrder(models.Model):
    STATUS_CHOICES = [
        ("draft", "Draft"),
        ("submitted", "Submitted"),
        ("approved", "Approved"),
        ("partially_received", "Partially received"),
        ("received", "Received"),
        ("cancelled", "Cancelled"),
    ]

    po_no = models.CharField(max_length=24, unique=True, blank=True)
    supplier = models.ForeignKey(
        Supplier,
        on_delete=models.PROTECT,
        related_name="purchase_orders",
    )
    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default="draft",
    )
    total = models.DecimalField(
        max_digits=14,
        decimal_places=2,
        default=Decimal("0.00"),
    )
    notes = models.TextField(blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="inventory_pos_created",
    )
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="inventory_pos_approved",
    )
    approved_at = models.DateTimeField(null=True, blank=True)
    cancelled_at = models.DateTimeField(null=True, blank=True)
    cancel_reason = models.TextField(blank=True)
    receive_idempotency_key = models.CharField(
        max_length=120, blank=True, null=True,
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "inventory_purchase_order"
        ordering = ["-created_at", "-id"]

    def __str__(self):
        return self.po_no or f"PO #{self.pk}"

    def save(self, *args, **kwargs):
        if not self.po_no:
            super().save(*args, **kwargs)
            self.po_no = f"PO-{1000 + self.pk}"
            super().save(update_fields=["po_no", "updated_at"])
            return
        super().save(*args, **kwargs)


class PurchaseOrderLine(models.Model):
    po = models.ForeignKey(
        PurchaseOrder,
        on_delete=models.CASCADE,
        related_name="lines",
    )
    product = models.ForeignKey(
        Product,
        on_delete=models.PROTECT,
        related_name="po_lines",
    )
    qty_ordered = models.PositiveIntegerField()
    qty_received = models.PositiveIntegerField(default=0)
    unit_cost = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=Decimal("0.00"),
    )
    tax_rate = models.DecimalField(
        max_digits=6,
        decimal_places=2,
        default=Decimal("0.00"),
    )
    line_total = models.DecimalField(
        max_digits=14,
        decimal_places=2,
        default=Decimal("0.00"),
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "inventory_po_line"
        ordering = ["id"]

    def __str__(self):
        return f"{self.product.sku} x{self.qty_ordered}"
