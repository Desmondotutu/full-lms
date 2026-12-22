from rest_framework import serializers

from inventory.models import (
    Product,
    PurchaseOrder,
    PurchaseOrderLine,
    StockLedgerEntry,
    Supplier,
)


class ProductSerializer(serializers.ModelSerializer):
    class Meta:
        model = Product
        fields = [
            "id",
            "sku",
            "name",
            "category",
            "unit",
            "reorder_point",
            "current_stock",
            "moving_avg_cost",
            "is_active",
            "notes",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["id", "current_stock", "moving_avg_cost", "created_at", "updated_at"]


class StockLedgerEntrySerializer(serializers.ModelSerializer):
    product_sku = serializers.CharField(source="product.sku", read_only=True)
    recipient_name = serializers.CharField(source="recipient.username", read_only=True)

    class Meta:
        model = StockLedgerEntry
        fields = [
            "id",
            "product",
            "product_sku",
            "txn_type",
            "quantity",
            "qty_before",
            "qty_after",
            "unit_cost",
            "reference",
            "notes",
            "recipient",
            "recipient_name",
            "purpose",
            "idempotency_key",
            "reversed_entry",
            "created_by",
            "created_at",
        ]
        read_only_fields = [
            "id",
            "qty_before",
            "qty_after",
            "created_at",
        ]


class SupplierSerializer(serializers.ModelSerializer):
    class Meta:
        model = Supplier
        fields = [
            "id",
            "name",
            "contact",
            "email",
            "phone",
            "address",
            "is_active",
            "notes",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["id", "created_at", "updated_at"]


class PurchaseOrderLineSerializer(serializers.ModelSerializer):
    product_sku = serializers.CharField(source="product.sku", read_only=True)
    product_name = serializers.CharField(source="product.name", read_only=True)

    class Meta:
        model = PurchaseOrderLine
        fields = [
            "id",
            "product",
            "product_sku",
            "product_name",
            "qty_ordered",
            "qty_received",
            "unit_cost",
            "tax_rate",
            "line_total",
            "created_at",
        ]
        read_only_fields = ["id", "qty_received", "line_total", "created_at"]


class PurchaseOrderSerializer(serializers.ModelSerializer):
    supplier_name = serializers.CharField(source="supplier.name", read_only=True)
    created_by_name = serializers.CharField(
        source="created_by.username",
        read_only=True,
    )
    approved_by_name = serializers.CharField(
        source="approved_by.username",
        read_only=True,
    )
    lines = PurchaseOrderLineSerializer(many=True, read_only=True)

    class Meta:
        model = PurchaseOrder
        fields = [
            "id",
            "po_no",
            "supplier",
            "supplier_name",
            "status",
            "total",
            "notes",
            "created_by",
            "created_by_name",
            "approved_by",
            "approved_by_name",
            "approved_at",
            "cancelled_at",
            "cancel_reason",
            "lines",
            "created_at",
            "updated_at",
        ]
        read_only_fields = [
            "id",
            "po_no",
            "status",
            "total",
            "created_by",
            "approved_by",
            "approved_at",
            "cancelled_at",
            "cancel_reason",
            "created_at",
            "updated_at",
        ]
