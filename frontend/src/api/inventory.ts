import client from './client';
import type { PaginatedResponse } from './pagination';

export type ProductCategory =
  | 'spare'
  | 'consumable'
  | 'tool'
  | 'equipment'
  | 'other';

export interface InventoryProduct {
  id: number;
  sku: string;
  name: string;
  category: ProductCategory;
  unit: string;
  reorder_point: number;
  current_stock: number;
  moving_avg_cost: string;
  is_active: boolean;
  notes: string;
}

export interface StockLedgerEntry {
  id: number;
  product: number;
  product_sku: string;
  txn_type: 'receipt' | 'issue' | 'adjustment' | 'reversal';
  quantity: number;
  qty_before: number;
  qty_after: number;
  unit_cost: string;
  reference: string;
  notes: string;
  recipient: number | null;
  recipient_name: string | null;
  purpose: string;
  created_at: string;
}

export interface Supplier {
  id: number;
  name: string;
  contact: string;
  email: string;
  phone: string;
  address: string;
  is_active: boolean;
  notes: string;
}

export interface PurchaseOrderLine {
  id: number;
  product: number;
  product_sku: string;
  product_name: string;
  qty_ordered: number;
  qty_received: number;
  unit_cost: string;
  tax_rate: string;
  line_total: string;
}

export interface PurchaseOrder {
  id: number;
  po_no: string;
  supplier: number;
  supplier_name: string;
  status: 'draft' | 'submitted' | 'approved' | 'partially_received' | 'received' | 'cancelled';
  total: string;
  notes: string;
  created_by: number | null;
  created_by_name: string | null;
  approved_by: number | null;
  approved_by_name: string | null;
  approved_at: string | null;
  cancelled_at: string | null;
  cancel_reason: string;
  lines: PurchaseOrderLine[];
  created_at: string;
  updated_at: string;
}

type List<T> = PaginatedResponse<T> | T[];

export const inventoryApi = {
  products(params?: Record<string, string>) {
    return client.get<List<InventoryProduct>>('/inventory/products/', { params });
  },
  createProduct(data: Partial<InventoryProduct> & { sku: string; name: string }) {
    return client.post<InventoryProduct>('/inventory/products/', data);
  },
  updateProduct(id: number, data: Partial<InventoryProduct>) {
    return client.patch<InventoryProduct>(`/inventory/products/${id}/`, data);
  },
  importProductsCsv(file: File, dryRun = false) {
    const form = new FormData();
    form.append('file', file);
    if (dryRun) form.append('dry_run', 'true');
    return client.post<{ total_rows: number; success_count: number; error_count: number; errors: any[] }>(
      '/inventory/products/import_csv/',
      form,
      { },
    );
  },
  receipt(id: number, data: { quantity: number; unit_cost: string; reference?: string; notes?: string }) {
    return client.post<StockLedgerEntry>(`/inventory/products/${id}/receipt/`, data);
  },
  issue(id: number, data: { quantity: number; recipient?: number | null; purpose?: string; reference?: string; notes?: string }) {
    return client.post<StockLedgerEntry>(`/inventory/products/${id}/issue/`, data);
  },
  adjust(id: number, data: { quantity: number; reason?: string; reference?: string; notes?: string }) {
    return client.post<StockLedgerEntry>(`/inventory/products/${id}/adjust/`, data);
  },
  ledger(params?: Record<string, string>) {
    return client.get<List<StockLedgerEntry>>('/inventory/ledger/', { params });
  },
  reverseLedger(id: number, data: { reason?: string } = {}) {
    return client.post<StockLedgerEntry>(`/inventory/ledger/${id}/reverse/`, data);
  },
  reorderSummary() {
    return client.get<InventoryProduct[]>('/inventory/reorder-summary/');
  },
  // Suppliers
  suppliers(params?: Record<string, string>) {
    return client.get<List<Supplier>>('/inventory/suppliers/', { params });
  },
  createSupplier(data: Partial<Supplier> & { name: string }) {
    return client.post<Supplier>('/inventory/suppliers/', data);
  },
  updateSupplier(id: number, data: Partial<Supplier>) {
    return client.patch<Supplier>(`/inventory/suppliers/${id}/`, data);
  },
  // Purchase orders
  purchaseOrders(params?: Record<string, string>) {
    return client.get<List<PurchaseOrder>>('/inventory/purchase-orders/', { params });
  },
  createPurchaseOrder(data: { supplier: number; lines: { product: number; qty_ordered: number; unit_cost?: string; tax_rate?: string }[]; notes?: string }) {
    return client.post<PurchaseOrder>('/inventory/purchase-orders/', data);
  },
  submitPurchaseOrder(id: number) {
    return client.post<PurchaseOrder>(`/inventory/purchase-orders/${id}/submit/`, {});
  },
  approvePurchaseOrder(id: number) {
    return client.post<PurchaseOrder>(`/inventory/purchase-orders/${id}/approve/`, {});
  },
  receivePurchaseOrder(id: number, lines?: { line_id: number; quantity: number }[], idempotencyKey?: string) {
    return client.post<PurchaseOrder>(`/inventory/purchase-orders/${id}/receive/`, {
      ...(lines ? { lines } : {}),
      ...(idempotencyKey ? { idempotency_key: idempotencyKey } : {}),
    });
  },
  cancelPurchaseOrder(id: number, reason?: string) {
    return client.post<PurchaseOrder>(`/inventory/purchase-orders/${id}/cancel/`, { reason: reason || '' });
  },
  updatePurchaseOrder(id: number, data: { supplier?: number; notes?: string; lines?: { product: number; qty_ordered: number; unit_cost?: string; tax_rate?: string }[] }) {
    return client.patch<PurchaseOrder>(`/inventory/purchase-orders/${id}/`, data);
  },
};