from django.urls import include, path
from rest_framework.routers import DefaultRouter

from inventory.views import (
    ProductViewSet,
    PurchaseOrderViewSet,
    ReorderSummaryView,
    StockLedgerViewSet,
    SupplierViewSet,
)

router = DefaultRouter()
router.register("products", ProductViewSet, basename="inventory-product")
router.register("ledger", StockLedgerViewSet, basename="inventory-ledger")
router.register("suppliers", SupplierViewSet, basename="inventory-supplier")
router.register("purchase-orders", PurchaseOrderViewSet, basename="inventory-po")

urlpatterns = [
    path("", include(router.urls)),
    path("reorder-summary/", ReorderSummaryView.as_view(), name="inventory-reorder-summary"),
]
