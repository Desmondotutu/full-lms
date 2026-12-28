from __future__ import annotations

from django.db import models
from django.db.models import Q
from django.shortcuts import get_object_or_404
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.permissions import BasePermission, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from inventory import services
from inventory.models import (
    Product,
    PurchaseOrder,
    StockLedgerEntry,
    Supplier,
)
from inventory.serializers import (
    ProductSerializer,
    PurchaseOrderSerializer,
    StockLedgerEntrySerializer,
    SupplierSerializer,
)


class IsInventoryStaff(BasePermission):
    """Inventory desk: admins + explicitly granted users only.

    28 Dec 2026 ruling — no is_staff blanket and no teaching/coordinator
    role list. Access is the ``inventory.manage`` permission:
    institution_admin/platform_admin hold it by default; anyone else
    needs an explicit grant (admin assigns a CustomRole carrying it).
    """

    message = "Only administrators and explicitly granted users may use this desk."

    def has_permission(self, request, view):
        from core_platform.rbac import Permission, has_permission

        user = request.user
        return bool(
            user
            and user.is_authenticated
            and has_permission(user, Permission.INVENTORY_MANAGE)
        )


def _error(exc):
    if isinstance(exc, ValueError):
        return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
    raise exc


class ProductViewSet(viewsets.ModelViewSet):
    queryset = Product.objects.all()
    serializer_class = ProductSerializer
    permission_classes = [IsAuthenticated, IsInventoryStaff]

    def get_queryset(self):
        qs = super().get_queryset()
        params = self.request.query_params
        if category := params.get("category"):
            qs = qs.filter(category=category)
        if params.get("active") in ("1", "true", "True"):
            qs = qs.filter(is_active=True)
        if params.get("low_stock") in ("1", "true", "True"):
            qs = qs.filter(
                reorder_point__gt=0,
                current_stock__lte=models.F("reorder_point"),
            )
        search = params.get("search")
        if search:
            qs = qs.filter(Q(sku__icontains=search) | Q(name__icontains=search))
        return qs.order_by("sku", "id")

    def perform_create(self, serializer):
        product = serializer.save()
        services._audit(
            "inventory.product_created",
            "product",
            product.id,
            self.request.user,
            sku=product.sku,
        )

    @action(detail=False, methods=["post"])
    def import_csv(self, request):
        file_obj = request.FILES.get("file")
        if not file_obj:
            return Response(
                {"detail": "CSV file is required."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        dry_run = str(
            request.query_params.get("dry_run")
            or request.data.get("dry_run")
            or ""
        ).lower() in ("1", "true", "yes")
        result = services.import_products_csv(
            file_obj, actor=request.user, dry_run=dry_run,
        )
        return Response(result, status=status.HTTP_201_CREATED if (not dry_run and result["success_count"]) else status.HTTP_200_OK)

    @action(detail=True, methods=["post"])
    def receipt(self, request, pk=None):
        product = self.get_object()
        try:
            entry = services.post_receipt(
                product,
                quantity=int(request.data.get("quantity", 0)),
                unit_cost=request.data.get("unit_cost", "0.00"),
                reference=request.data.get("reference", ""),
                notes=request.data.get("notes", ""),
                actor=request.user,
                idempotency_key=request.data.get("idempotency_key") or None,
            )
        except Exception as exc:  # noqa: BLE001
            return _error(exc)
        return Response(
            StockLedgerEntrySerializer(entry).data,
            status=status.HTTP_201_CREATED,
        )

    @action(detail=True, methods=["post"])
    def issue(self, request, pk=None):
        product = self.get_object()
        recipient_id = request.data.get("recipient")
        recipient = None
        if recipient_id:
            from accounts.models.custom_user import CustomUser

            recipient = get_object_or_404(CustomUser, pk=recipient_id)
        try:
            entry = services.post_issue(
                product,
                quantity=int(request.data.get("quantity", 0)),
                recipient=recipient,
                purpose=request.data.get("purpose", ""),
                reference=request.data.get("reference", ""),
                notes=request.data.get("notes", ""),
                actor=request.user,
                idempotency_key=request.data.get("idempotency_key") or None,
            )
        except Exception as exc:  # noqa: BLE001
            return _error(exc)
        return Response(
            StockLedgerEntrySerializer(entry).data,
            status=status.HTTP_201_CREATED,
        )

    @action(detail=True, methods=["post"])
    def adjust(self, request, pk=None):
        product = self.get_object()
        try:
            entry = services.post_adjustment(
                product,
                quantity=int(request.data.get("quantity", 0)),
                reason=request.data.get("reason", ""),
                reference=request.data.get("reference", ""),
                notes=request.data.get("notes", ""),
                actor=request.user,
                idempotency_key=request.data.get("idempotency_key") or None,
            )
        except Exception as exc:  # noqa: BLE001
            return _error(exc)
        return Response(
            StockLedgerEntrySerializer(entry).data,
            status=status.HTTP_201_CREATED,
        )


class StockLedgerViewSet(viewsets.ReadOnlyModelViewSet):
    queryset = StockLedgerEntry.objects.select_related("product", "recipient").all()
    serializer_class = StockLedgerEntrySerializer
    permission_classes = [IsAuthenticated, IsInventoryStaff]

    def get_queryset(self):
        qs = super().get_queryset()
        params = self.request.query_params
        if product_id := params.get("product"):
            qs = qs.filter(product_id=product_id)
        if txn_type := params.get("txn_type"):
            qs = qs.filter(txn_type=txn_type)
        if recipient_id := params.get("recipient"):
            qs = qs.filter(recipient_id=recipient_id)
        return qs.order_by("-created_at", "-id")

    @action(detail=True, methods=["post"])
    def reverse(self, request, pk=None):
        entry = self.get_object()
        try:
            reversal = services.reverse_entry(
                entry,
                reason=request.data.get("reason", ""),
                actor=request.user,
                idempotency_key=request.data.get("idempotency_key") or None,
            )
        except Exception as exc:  # noqa: BLE001
            return _error(exc)
        return Response(
            StockLedgerEntrySerializer(reversal).data,
            status=status.HTTP_201_CREATED,
        )


class ReorderSummaryView(APIView):
    permission_classes = [IsAuthenticated, IsInventoryStaff]

    def get(self, request):
        products = Product.objects.filter(
            is_active=True,
            reorder_point__gt=0,
            current_stock__lte=models.F("reorder_point"),
        ).order_by("sku")
        return Response(ProductSerializer(products, many=True).data)


class SupplierViewSet(viewsets.ModelViewSet):
    queryset = Supplier.objects.all()
    serializer_class = SupplierSerializer
    permission_classes = [IsAuthenticated, IsInventoryStaff]

    def get_queryset(self):
        qs = super().get_queryset()
        params = self.request.query_params
        if params.get("active") in ("1", "true", "True"):
            qs = qs.filter(is_active=True)
        search = params.get("search")
        if search:
            qs = qs.filter(Q(name__icontains=search) | Q(contact__icontains=search))
        return qs.order_by("name", "id")

    def perform_create(self, serializer):
        supplier = serializer.save()
        services._audit(
            "inventory.supplier_created",
            "supplier",
            supplier.id,
            self.request.user,
            name=supplier.name,
        )


class PurchaseOrderViewSet(viewsets.ModelViewSet):
    queryset = (
        PurchaseOrder.objects.select_related(
            "supplier",
            "created_by",
            "approved_by",
        )
        .prefetch_related("lines__product")
        .all()
    )
    serializer_class = PurchaseOrderSerializer
    permission_classes = [IsAuthenticated, IsInventoryStaff]

    def get_queryset(self):
        qs = super().get_queryset()
        params = self.request.query_params
        if status_filter := params.get("status"):
            qs = qs.filter(status=status_filter)
        if supplier_id := params.get("supplier"):
            qs = qs.filter(supplier_id=supplier_id)
        return qs.order_by("-created_at", "-id")

    def create(self, request, *args, **kwargs):
        data = request.data
        supplier_id = data.get("supplier")
        supplier = get_object_or_404(Supplier, pk=supplier_id)
        lines = data.get("lines") or []
        try:
            po = services.create_purchase_order(
                supplier=supplier,
                lines=lines,
                actor=request.user,
                notes=data.get("notes", ""),
            )
        except Exception as exc:  # noqa: BLE001
            return _error(exc)
        return Response(
            PurchaseOrderSerializer(po).data,
            status=status.HTTP_201_CREATED,
        )

    def _apply_lines(self, po, data):
        if "lines" not in data:
            return False
        lines = data.get("lines") or []
        po = services.replace_purchase_order_lines(po, lines)
        if "supplier" in data:
            po.supplier = Supplier.objects.get(pk=data["supplier"])
        if "notes" in data:
            po.notes = data.get("notes", "")
        po.save(update_fields=["supplier", "notes", "updated_at"])
        return po

    def update(self, request, *args, **kwargs):
        po = self.get_object()
        if po.status != "draft":
            return Response(
                {"detail": "Only draft POs can be edited."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        try:
            updated = self._apply_lines(po, request.data)
            if updated:
                return Response(PurchaseOrderSerializer(updated).data)
        except Exception as exc:  # noqa: BLE001
            return _error(exc)
        return super().update(request, *args, **kwargs)

    def partial_update(self, request, *args, **kwargs):
        po = self.get_object()
        if po.status != "draft":
            return Response(
                {"detail": "Only draft POs can be edited."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        try:
            updated = self._apply_lines(po, request.data)
            if updated:
                return Response(PurchaseOrderSerializer(updated).data)
        except Exception as exc:  # noqa: BLE001
            return _error(exc)
        return super().partial_update(request, *args, **kwargs)

    def destroy(self, request, *args, **kwargs):
        po = self.get_object()
        if po.status != "draft":
            return Response(
                {"detail": "Only draft POs can be deleted."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        return super().destroy(request, *args, **kwargs)

    @action(detail=True, methods=["post"])
    def submit(self, request, pk=None):
        po = self.get_object()
        try:
            po = services.submit_purchase_order(po, request.user)
        except Exception as exc:  # noqa: BLE001
            return _error(exc)
        return Response(PurchaseOrderSerializer(po).data)

    @action(detail=True, methods=["post"])
    def approve(self, request, pk=None):
        po = self.get_object()
        try:
            po = services.approve_purchase_order(po, request.user)
        except Exception as exc:  # noqa: BLE001
            return _error(exc)
        return Response(PurchaseOrderSerializer(po).data)

    @action(detail=True, methods=["post"])
    def receive(self, request, pk=None):
        po = self.get_object()
        lines = request.data.get("lines")
        try:
            po = services.receive_purchase_order(
                po,
                lines=lines,
                actor=request.user,
                idempotency_key=request.data.get("idempotency_key"),
            )
        except Exception as exc:  # noqa: BLE001
            return _error(exc)
        return Response(PurchaseOrderSerializer(po).data)

    @action(detail=True, methods=["post"])
    def cancel(self, request, pk=None):
        po = self.get_object()
        try:
            po = services.cancel_purchase_order(
                po,
                request.user,
                reason=request.data.get("reason", ""),
            )
        except Exception as exc:  # noqa: BLE001
            return _error(exc)
        return Response(PurchaseOrderSerializer(po).data)
