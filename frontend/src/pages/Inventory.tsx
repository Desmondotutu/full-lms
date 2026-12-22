import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';

import { inventoryApi, type InventoryProduct, type StockLedgerEntry, type Supplier, type PurchaseOrder, type PurchaseOrderLine } from '@/api/inventory';
import client from '@/api/client';
import { unpackList } from '@/api/pagination';
import { useToast } from '@/hooks/useToast';
import { Modal } from '@/components/Modal';

function errorDetail(error: unknown, fallback: string): string {
  const detail = (error as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail;
  return typeof detail === 'string' ? detail : fallback;
}

export default function Inventory() {
  const { t } = useTranslation();
  const { toast } = useToast();
  const queryClient = useQueryClient();
  const [tab, setTab] = useState<'products' | 'ledger' | 'reorder' | 'suppliers' | 'purchaseOrders'>('products');
  const [createOpen, setCreateOpen] = useState(false);
  const [newSku, setNewSku] = useState('');
  const [newName, setNewName] = useState('');
  const [newCategory, setNewCategory] = useState('other');
  const [newUnit, setNewUnit] = useState('each');
  const [newReorder, setNewReorder] = useState('0');
  const [newNotes, setNewNotes] = useState('');
  const [actionTarget, setActionTarget] = useState<InventoryProduct | null>(null);
  const [actionType, setActionType] = useState<'receipt' | 'issue' | 'adjust' | null>(null);
  const [qty, setQty] = useState('');
  const [unitCost, setUnitCost] = useState('');
  const [reference, setReference] = useState('');
  const [notes, setNotes] = useState('');
  const [purpose, setPurpose] = useState('');
  // CSV import
  const [csvFile, setCsvFile] = useState<File | null>(null);
  const [csvOpen, setCsvOpen] = useState(false);
  // Suppliers
  const [supplierOpen, setSupplierOpen] = useState(false);
  const [supplierName, setSupplierName] = useState('');
  const [supplierContact, setSupplierContact] = useState('');
  const [supplierEmail, setSupplierEmail] = useState('');
  const [supplierPhone, setSupplierPhone] = useState('');
  const [supplierAddress, setSupplierAddress] = useState('');
  const [supplierNotes, setSupplierNotes] = useState('');
  // Purchase orders
  const [poOpen, setPoOpen] = useState(false);
  const [poSupplier, setPoSupplier] = useState('');
  const [poNotes, setPoNotes] = useState('');
  const [poLines, setPoLines] = useState<{ product: string; qty: string; unitCost: string; taxRate: string }[]>([
    { product: '', qty: '1', unitCost: '0.00', taxRate: '0' },
  ]);
  const [poActionTarget, setPoActionTarget] = useState<PurchaseOrder | null>(null);
  const [poAction, setPoAction] = useState<'submit' | 'approve' | 'receive' | 'cancel' | null>(null);
  const [cancelReason, setCancelReason] = useState('');
  const [poReceiveQtys, setPoReceiveQtys] = useState<Record<number, string>>({});
  const [poReceiveKey, setPoReceiveKey] = useState('');
  // CSV preview
  const [csvPreview, setCsvPreview] = useState<{ total_rows: number; success_count: number; error_count: number; errors: any[] } | null>(null);
  // Recipient picker for issue
  const [recipientQuery, setRecipientQuery] = useState('');
  const [recipientResults, setRecipientResults] = useState<any[]>([]);
  const [recipientId, setRecipientId] = useState('');
  // Product edit
  const [editProduct, setEditProduct] = useState<InventoryProduct | null>(null);
  const [editProductFields, setEditProductFields] = useState({ sku: '', name: '', category: 'other', unit: 'each', reorder_point: '0', notes: '', is_active: true });
  // Supplier edit
  const [editSupplier, setEditSupplier] = useState<Supplier | null>(null);
  const [editSupplierFields, setEditSupplierFields] = useState({ name: '', contact: '', email: '', phone: '', address: '', notes: '', is_active: true });
  // Draft PO edit
  const [editPo, setEditPo] = useState<PurchaseOrder | null>(null);
  const [editPoSupplier, setEditPoSupplier] = useState('');
  const [editPoNotes, setEditPoNotes] = useState('');
  const [editPoLines, setEditPoLines] = useState<{ product: string; qty: string; unitCost: string; taxRate: string }[]>([]);
  // Ledger filters
  const [ledgerProductFilter, setLedgerProductFilter] = useState('');
  const [ledgerTxnFilter, setLedgerTxnFilter] = useState('');

  const products = useQuery({
    queryKey: ['inventory-products'],
    queryFn: async () => (await inventoryApi.products()).data,
  });

  const ledger = useQuery({
    queryKey: ['inventory-ledger', ledgerProductFilter, ledgerTxnFilter],
    queryFn: async () => (await inventoryApi.ledger({ product: ledgerProductFilter, txn_type: ledgerTxnFilter })).data,
    enabled: tab === 'ledger',
  });

  const reorder = useQuery({
    queryKey: ['inventory-reorder'],
    queryFn: async () => (await inventoryApi.reorderSummary()).data,
    enabled: true,
  });

  const suppliers = useQuery({
    queryKey: ['inventory-suppliers'],
    queryFn: async () => (await inventoryApi.suppliers()).data,
    enabled: tab === 'suppliers' || tab === 'purchaseOrders' || editPo !== null,
  });

  const purchaseOrders = useQuery({
    queryKey: ['inventory-purchase-orders'],
    queryFn: async () => (await inventoryApi.purchaseOrders()).data,
    enabled: tab === 'purchaseOrders',
  });

  const createProduct = useMutation({
    mutationFn: () =>
      inventoryApi.createProduct({
        sku: newSku,
        name: newName,
        category: newCategory as InventoryProduct['category'],
        unit: newUnit,
        reorder_point: parseInt(newReorder, 10) || 0,
        notes: newNotes,
      }),
    onSuccess: () => {
      setCreateOpen(false);
      setNewSku('');
      setNewName('');
      setNewCategory('other');
      setNewUnit('each');
      setNewReorder('0');
      setNewNotes('');
      invalidate();
      toast(t('inventory.productCreated', { defaultValue: 'Product created.' }), 'success');
    },
    onError: (error) => toast(errorDetail(error, t('common.failed', { defaultValue: 'Failed' })), 'error'),
  });

  const invalidate = () => {
    queryClient.invalidateQueries({ queryKey: ['inventory-products'] });
    queryClient.invalidateQueries({ queryKey: ['inventory-ledger'] });
    queryClient.invalidateQueries({ queryKey: ['inventory-reorder'] });
    queryClient.invalidateQueries({ queryKey: ['inventory-suppliers'] });
    queryClient.invalidateQueries({ queryKey: ['inventory-purchase-orders'] });
  };

  const importCsv = useMutation({
    mutationFn: () => {
      if (!csvFile) throw new Error('no file');
      return inventoryApi.importProductsCsv(csvFile);
    },
    onSuccess: (res) => {
      const data = res.data;
      setCsvOpen(false);
      setCsvFile(null);
      invalidate();
      toast(
        `Imported ${data.success_count}/${data.total_rows} rows (${data.error_count} errors).`,
        data.error_count ? 'error' : 'success',
      );
    },
    onError: (error) => toast(errorDetail(error, t('common.failed', { defaultValue: 'Failed' })), 'error'),
  });

  const createSupplierMut = useMutation({
    mutationFn: () =>
      inventoryApi.createSupplier({
        name: supplierName,
        contact: supplierContact,
        email: supplierEmail,
        phone: supplierPhone,
        address: supplierAddress,
        notes: supplierNotes,
      }),
    onSuccess: () => {
      setSupplierOpen(false);
      setSupplierName('');
      setSupplierContact('');
      setSupplierEmail('');
      setSupplierPhone('');
      setSupplierAddress('');
      setSupplierNotes('');
      invalidate();
      toast(t('inventory.supplierCreated', { defaultValue: 'Supplier created.' }), 'success');
    },
    onError: (error) => toast(errorDetail(error, t('common.failed', { defaultValue: 'Failed' })), 'error'),
  });

  const createPoMut = useMutation({
    mutationFn: () =>
      inventoryApi.createPurchaseOrder({
        supplier: parseInt(poSupplier, 10),
        notes: poNotes,
        lines: poLines
          .filter((l) => l.product)
          .map((l) => ({
            product: parseInt(l.product, 10),
            qty_ordered: parseInt(l.qty, 10) || 1,
            unit_cost: l.unitCost || '0.00',
            tax_rate: l.taxRate || '0',
          })),
      }),
    onSuccess: () => {
      setPoOpen(false);
      setPoSupplier('');
      setPoNotes('');
      setPoLines([{ product: '', qty: '1', unitCost: '0.00', taxRate: '0' }]);
      invalidate();
      toast(t('inventory.poCreated', { defaultValue: 'Purchase order created.' }), 'success');
    },
    onError: (error) => toast(errorDetail(error, t('common.failed', { defaultValue: 'Failed' })), 'error'),
  });

  const poActionMut = useMutation({
    mutationFn: () => {
      if (!poActionTarget || !poAction) throw new Error('no action');
      if (poAction === 'submit') return inventoryApi.submitPurchaseOrder(poActionTarget.id);
      if (poAction === 'approve') return inventoryApi.approvePurchaseOrder(poActionTarget.id);
      if (poAction === 'receive') {
        const lines = poActionTarget.lines
          .map((l) => ({ line_id: l.id, quantity: parseInt(poReceiveQtys[l.id] ?? '0', 10) || 0 }))
          .filter((l) => l.quantity > 0);
        return inventoryApi.receivePurchaseOrder(poActionTarget.id, lines, poReceiveKey);
      }
      return inventoryApi.cancelPurchaseOrder(poActionTarget.id, cancelReason);
    },
    onSuccess: () => {
      setPoActionTarget(null);
      setPoAction(null);
      setCancelReason('');
      setPoReceiveQtys({});
      invalidate();
      toast(t('inventory.poUpdated', { defaultValue: 'Purchase order updated.' }), 'success');
    },
    onError: (error) => toast(errorDetail(error, t('common.failed', { defaultValue: 'Failed' })), 'error'),
  });

  const submitAction = useMutation({
    mutationFn: () => {
      if (!actionTarget || !actionType) throw new Error('no action');
      const q = parseInt(qty, 10);
      if (actionType === 'receipt') {
        return inventoryApi.receipt(actionTarget.id, {
          quantity: q,
          unit_cost: unitCost || '0.00',
          reference,
          notes,
        });
      }
      if (actionType === 'issue') {
        return inventoryApi.issue(actionTarget.id, {
          quantity: q,
          recipient: recipientId ? Number(recipientId) : null,
          purpose,
          reference,
          notes,
        });
      }
      return inventoryApi.adjust(actionTarget.id, {
        quantity: q,
        reason: notes || 'Adjustment',
        reference,
        notes,
      });
    },
    onSuccess: () => {
      setActionTarget(null);
      setActionType(null);
      setQty('');
      setUnitCost('');
      setReference('');
      setNotes('');
      setPurpose('');
      invalidate();
      toast(t('inventory.saved', { defaultValue: 'Stock movement saved.' }), 'success');
    },
    onError: (error) => toast(errorDetail(error, t('common.failed', { defaultValue: 'Failed' })), 'error'),
  });

  const openAction = (product: InventoryProduct, type: 'receipt' | 'issue' | 'adjust') => {
    setActionTarget(product);
    setActionType(type);
    setQty('');
    setUnitCost('');
    setReference('');
    setNotes('');
    setPurpose('');
    setRecipientQuery('');
    setRecipientResults([]);
    setRecipientId('');
  };

  const productList = unpackList(products.data) as InventoryProduct[];
  const ledgerList = unpackList(ledger.data) as StockLedgerEntry[];
  const reorderList = unpackList(reorder.data) as InventoryProduct[];
  const supplierList = unpackList(suppliers.data) as Supplier[];
  const poList = unpackList(purchaseOrders.data) as PurchaseOrder[];

  return (
    <div className="space-y-5">
      <header className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-2xl font-semibold text-neutral-900">
            {t('inventory.title', { defaultValue: 'Inventory' })}
          </h1>
          <p className="mt-1 text-sm text-neutral-500">
            {t('inventory.subtitle', { defaultValue: 'Stock ledger and internal issuance.' })}
          </p>
        </div>
        <div className="flex gap-2">
          <button
            type="button"
            onClick={() => setCsvOpen(true)}
            className="rounded border border-neutral-300 bg-white px-3 py-1.5 text-xs text-neutral-700 hover:bg-neutral-100"
          >
            {t('inventory.importCsv', { defaultValue: 'Import CSV' })}
          </button>
          <button
            type="button"
            onClick={() => setCreateOpen(true)}
            className="rounded bg-primary-700 px-3 py-1.5 text-xs font-medium text-white hover:bg-primary-800"
          >
            {t('inventory.newProduct', { defaultValue: 'New product' })}
          </button>
        </div>
      </header>

      {reorderList.length > 0 ? (
        <div className="rounded border border-amber-200 bg-amber-50 px-3 py-2 text-sm text-amber-800">
          Low stock: {reorderList.length} product(s) below reorder point.
        </div>
      ) : null}

      <div className="flex gap-2 border-b border-neutral-200 flex-wrap">
        {(['products', 'ledger', 'reorder', 'suppliers', 'purchaseOrders'] as const).map((k) => (
          <button
            key={k}
            type="button"
            onClick={() => setTab(k)}
            className={`px-3 py-2 text-sm font-medium ${
              tab === k
                ? 'border-b-2 border-primary-700 text-primary-700'
                : 'text-neutral-500 hover:text-neutral-700'
            }`}
          >
            {t(`inventory.tab.${k}`, { defaultValue: k })}{k === 'reorder' && reorderList.length ? ` (${reorderList.length})` : ''}
          </button>
        ))}
      </div>

      {tab === 'products' ? (
        <div className="rounded border border-neutral-200 bg-white p-3 text-sm">
          Inventory value: {productList.reduce((sum, p) => sum + p.current_stock * Number(p.moving_avg_cost || 0), 0).toFixed(2)}
        </div>
      ) : null}
      {tab === 'products' ? (
        products.isLoading ? (
          <p className="text-sm text-neutral-500">{t('common.loading')}</p>
        ) : productList.length === 0 ? (
          <p className="text-sm text-neutral-500">
            {t('inventory.noProducts', { defaultValue: 'No products yet.' })}
          </p>
        ) : (
          <ul className="space-y-2">
            {productList.map((p) => (
              <li
                key={p.id}
                className="flex flex-wrap items-center justify-between gap-2 rounded border border-neutral-200 bg-white p-3"
              >
                <div>
                  <p className="text-sm font-semibold text-neutral-900">
                    {p.sku} · {p.name}
                  </p>
                  <p className="text-xs text-neutral-500">
                    {p.category} · {p.current_stock} {p.unit} · avg {p.moving_avg_cost}
                    {p.current_stock <= p.reorder_point ? ' · LOW' : ''}
                  </p>
                </div>
                <div className="flex gap-2">
                  <button
                    type="button"
                    onClick={() => {
                      setEditProduct(p);
                      setEditProductFields({
                        sku: p.sku,
                        name: p.name,
                        category: p.category,
                        unit: p.unit,
                        reorder_point: String(p.reorder_point),
                        notes: p.notes,
                        is_active: p.is_active,
                      });
                    }}
                    className="rounded border border-neutral-300 bg-white px-3 py-1.5 text-xs text-neutral-700 hover:bg-neutral-100"
                  >
                    Edit
                  </button>
                  <button
                    type="button"
                    onClick={async () => {
                      await inventoryApi.updateProduct(p.id, { is_active: false });
                      invalidate();
                    }}
                    className="rounded border border-neutral-300 bg-white px-3 py-1.5 text-xs text-neutral-700 hover:bg-neutral-100"
                  >
                    Deactivate
                  </button>
                  <button
                    type="button"
                    onClick={() => openAction(p, 'receipt')}
                    className="rounded border border-neutral-300 bg-white px-3 py-1.5 text-xs text-neutral-700 hover:bg-neutral-100"
                  >
                    {t('inventory.receipt', { defaultValue: 'Receipt' })}
                  </button>
                  <button
                    type="button"
                    onClick={() => openAction(p, 'issue')}
                    className="rounded border border-neutral-300 bg-white px-3 py-1.5 text-xs text-neutral-700 hover:bg-neutral-100"
                  >
                    {t('inventory.issue', { defaultValue: 'Issue' })}
                  </button>
                  <button
                    type="button"
                    onClick={() => openAction(p, 'adjust')}
                    className="rounded border border-neutral-300 bg-white px-3 py-1.5 text-xs text-neutral-700 hover:bg-neutral-100"
                  >
                    {t('inventory.adjust', { defaultValue: 'Adjust' })}
                  </button>
                </div>
              </li>
            ))}
          </ul>
        )
      ) : null}

      {tab === 'ledger' ? (
        <div className="space-y-3">
          <div className="flex gap-2">
            <input value={ledgerProductFilter} onChange={(e) => setLedgerProductFilter(e.target.value)} placeholder="product id" className="rounded border border-neutral-300 px-2 py-1 text-xs" />
            <select value={ledgerTxnFilter} onChange={(e) => setLedgerTxnFilter(e.target.value)} className="rounded border border-neutral-300 px-2 py-1 text-xs">
              <option value="">all types</option>
              <option value="receipt">receipt</option>
              <option value="purchase">purchase</option>
              <option value="issue">issue</option>
              <option value="adjustment">adjustment</option>
              <option value="reversal">reversal</option>
            </select>
          </div>
          {ledger.isLoading ? (
            <p className="text-sm text-neutral-500">{t('common.loading')}</p>
          ) : ledgerList.length === 0 ? (
            <p className="text-sm text-neutral-500">
              {t('inventory.noLedger', { defaultValue: 'No ledger entries yet.' })}
            </p>
          ) : (
            <ul className="space-y-2">
            {ledgerList.map((e) => (
              <li
                key={e.id}
                className="rounded border border-neutral-200 bg-white p-3 text-sm"
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span className="font-semibold text-neutral-900">
                    {e.product_sku} · {e.txn_type}
                  </span>
                  <span className="text-xs text-neutral-500">
                    {new Date(e.created_at).toLocaleString()}
                  </span>
                </div>
                <p className="text-xs text-neutral-500">
                  {e.qty_before} → {e.qty_after} ({e.quantity >= 0 ? `+${e.quantity}` : e.quantity}) · {e.unit_cost}
                  {e.purpose ? ` · ${e.purpose}` : ''}
                  {e.reference ? ` · ${e.reference}` : ''}
                </p>
              </li>
            ))}
          </ul>
        )}
        </div>
      ) : null}

      {tab === 'reorder' ? (
        reorder.isLoading ? (
          <p className="text-sm text-neutral-500">{t('common.loading')}</p>
        ) : reorderList.length === 0 ? (
          <p className="text-sm text-neutral-500">
            {t('inventory.noReorder', { defaultValue: 'No reorder alerts.' })}
          </p>
        ) : (
          <ul className="space-y-2">
            {reorderList.map((p) => (
              <li
                key={p.id}
                className="rounded border border-amber-200 bg-amber-50 p-3 text-sm"
              >
                <p className="font-semibold text-amber-900">
                  {p.sku} · {p.name}
                </p>
                <p className="text-xs text-amber-700">
                  {p.current_stock} {p.unit} on hand · reorder point {p.reorder_point}
                </p>
              </li>
            ))}
          </ul>
        )
      ) : null}

      {tab === 'suppliers' ? (
        <div className="space-y-3">
          <div className="flex justify-end">
            <button
              type="button"
              onClick={() => setSupplierOpen(true)}
              className="rounded bg-primary-700 px-3 py-1.5 text-xs font-medium text-white hover:bg-primary-800"
            >
              {t('inventory.newSupplier', { defaultValue: 'New supplier' })}
            </button>
          </div>
          {suppliers.isLoading ? (
            <p className="text-sm text-neutral-500">{t('common.loading')}</p>
          ) : supplierList.length === 0 ? (
            <p className="text-sm text-neutral-500">{t('inventory.noSuppliers', { defaultValue: 'No suppliers yet.' })}</p>
          ) : (
            <ul className="space-y-2">
              {supplierList.map((s) => (
                <li key={s.id} className="rounded border border-neutral-200 bg-white p-3 text-sm">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div>
                      <p className="font-semibold text-neutral-900">{s.name}</p>
                      <p className="text-xs text-neutral-500">
                        {s.contact || '—'} · {s.email || '—'} · {s.phone || '—'}
                      </p>
                      {s.notes ? <p className="text-xs text-neutral-500">{s.notes}</p> : null}
                    </div>
                    <div className="flex gap-2">
                      <button type="button" onClick={() => {
                        setEditSupplier(s);
                        setEditSupplierFields({ name: s.name, contact: s.contact, email: s.email, phone: s.phone, address: s.address, notes: s.notes, is_active: s.is_active });
                      }} className="rounded border border-neutral-300 bg-white px-2 py-1 text-xs">Edit</button>
                      <button type="button" onClick={async () => { await inventoryApi.updateSupplier(s.id, { is_active: false }); invalidate(); }} className="rounded border border-neutral-300 bg-white px-2 py-1 text-xs">Deactivate</button>
                    </div>
                  </div>
                </li>
              ))}
            </ul>
          )}
        </div>
      ) : null}

      {tab === 'purchaseOrders' ? (
        <div className="space-y-3">
          <div className="flex justify-end">
            <button
              type="button"
              onClick={() => setPoOpen(true)}
              className="rounded bg-primary-700 px-3 py-1.5 text-xs font-medium text-white hover:bg-primary-800"
            >
              {t('inventory.newPo', { defaultValue: 'New purchase order' })}
            </button>
          </div>
          {purchaseOrders.isLoading ? (
            <p className="text-sm text-neutral-500">{t('common.loading')}</p>
          ) : poList.length === 0 ? (
            <p className="text-sm text-neutral-500">{t('inventory.noPo', { defaultValue: 'No purchase orders yet.' })}</p>
          ) : (
            <ul className="space-y-2">
              {poList.map((po) => (
                <li key={po.id} className="rounded border border-neutral-200 bg-white p-3 text-sm">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <p className="font-semibold text-neutral-900">
                      {po.po_no} · {po.supplier_name} · {po.status}
                    </p>
                    <p className="text-xs text-neutral-500">{po.total}</p>
                  </div>
                  <ul className="mt-1 space-y-0.5 text-xs text-neutral-600">
                    {po.lines.map((l: PurchaseOrderLine) => (
                      <li key={l.id}>
                        {l.product_sku} x{l.qty_ordered} (received {l.qty_received}) @ {l.unit_cost}
                      </li>
                    ))}
                  </ul>
                  <div className="mt-2 flex flex-wrap gap-2">
                    {po.status === 'draft' ? (
                      <>
                        <button type="button" onClick={() => {
                          setEditPo(po);
                          setEditPoSupplier(String(po.supplier));
                          setEditPoNotes(po.notes);
                          setEditPoLines(po.lines.map((l) => ({ product: String(l.product), qty: String(l.qty_ordered), unitCost: l.unit_cost, taxRate: l.tax_rate })));
                        }} className="rounded border border-neutral-300 bg-white px-2 py-1 text-xs">Edit</button>
                        <button type="button" onClick={() => { setPoActionTarget(po); setPoAction('submit'); }} className="rounded border border-neutral-300 bg-white px-2 py-1 text-xs">{t('inventory.submit', { defaultValue: 'Submit' })}</button>
                      </>
                    ) : null}
                    {po.status === 'submitted' ? (
                      <button type="button" onClick={() => { setPoActionTarget(po); setPoAction('approve'); }} className="rounded border border-neutral-300 bg-white px-2 py-1 text-xs">{t('inventory.approve', { defaultValue: 'Approve' })}</button>
                    ) : null}
                    {po.status === 'approved' || po.status === 'partially_received' ? (
                      <button type="button" onClick={() => { setPoActionTarget(po); setPoAction('receive'); const q: Record<number, string> = {}; po.lines.forEach((l) => { q[l.id] = String(l.qty_ordered - l.qty_received); }); setPoReceiveQtys(q); setPoReceiveKey(crypto.randomUUID()); }} className="rounded border border-neutral-300 bg-white px-2 py-1 text-xs">{t('inventory.receive', { defaultValue: 'Receive' })}</button>
                    ) : null}
                    {po.status !== 'received' && po.status !== 'cancelled' ? (
                      <button type="button" onClick={() => { setPoActionTarget(po); setPoAction('cancel'); }} className="rounded border border-neutral-300 bg-white px-2 py-1 text-xs">{t('inventory.cancel', { defaultValue: 'Cancel' })}</button>
                    ) : null}
                  </div>
                </li>
              ))}
            </ul>
          )}
        </div>
      ) : null}

      <Modal
        open={actionTarget !== null && actionType !== null}
        onClose={() => {
          setActionTarget(null);
          setActionType(null);
        }}
        title={
          actionType === 'receipt'
            ? t('inventory.receipt', { defaultValue: 'Receipt' })
            : actionType === 'issue'
              ? t('inventory.issue', { defaultValue: 'Issue' })
              : t('inventory.adjust', { defaultValue: 'Adjust' })
        }
      >
        <form
          className="space-y-3"
          onSubmit={(e) => {
            e.preventDefault();
            submitAction.mutate();
          }}
        >
          <label className="block text-xs text-neutral-600">
            {t('inventory.quantity', { defaultValue: 'Quantity' })}
            <input
              type="number"
              value={qty}
              onChange={(e) => setQty(e.target.value)}
              required
              className="mt-1 w-full rounded border border-neutral-300 px-2 py-1 text-sm"
            />
          </label>
          {actionType === 'receipt' ? (
            <label className="block text-xs text-neutral-600">
              {t('inventory.unitCost', { defaultValue: 'Unit cost' })}
              <input
                type="number"
                step="0.01"
                value={unitCost}
                onChange={(e) => setUnitCost(e.target.value)}
                className="mt-1 w-full rounded border border-neutral-300 px-2 py-1 text-sm"
              />
            </label>
          ) : null}
          {actionType === 'issue' ? (
            <>
              <label className="block text-xs text-neutral-600">
                {t('inventory.purpose', { defaultValue: 'Purpose' })}
                <input
                  value={purpose}
                  onChange={(e) => setPurpose(e.target.value)}
                  className="mt-1 w-full rounded border border-neutral-300 px-2 py-1 text-sm"
                />
              </label>
              <label className="block text-xs text-neutral-600">
                Recipient
                <input
                  value={recipientQuery}
                  onChange={async (e) => {
                    setRecipientQuery(e.target.value);
                    if (e.target.value.trim().length >= 2) {
                      try {
                        const res = await client.get('/users/search/', { params: { q: e.target.value } });
                        setRecipientResults(Array.isArray(res.data) ? res.data : res.data?.results ?? []);
                      } catch {
                        setRecipientResults([]);
                      }
                    } else {
                      setRecipientResults([]);
                    }
                  }}
                  placeholder="Search users"
                  className="mt-1 w-full rounded border border-neutral-300 px-2 py-1 text-sm"
                />
              </label>
              {recipientResults.length > 0 ? (
                <ul className="max-h-32 overflow-auto rounded border border-neutral-200 bg-white text-xs">
                  {recipientResults.map((u: any) => (
                    <li key={u.id}>
                      <button type="button" onClick={() => { setRecipientId(String(u.id)); setRecipientQuery(`${u.first_name} ${u.last_name}`.trim() || u.email); setRecipientResults([]); }} className="block w-full px-2 py-1 text-left hover:bg-neutral-100">
                        {u.first_name} {u.last_name} ({u.email})
                      </button>
                    </li>
                  ))}
                </ul>
              ) : null}
              {recipientId ? <p className="text-xs text-neutral-500">Selected recipient ID: {recipientId}</p> : null}
            </>
          ) : null}
          <label className="block text-xs text-neutral-600">
            {t('inventory.reference', { defaultValue: 'Reference' })}
            <input
              value={reference}
              onChange={(e) => setReference(e.target.value)}
              className="mt-1 w-full rounded border border-neutral-300 px-2 py-1 text-sm"
            />
          </label>
          <label className="block text-xs text-neutral-600">
            {t('inventory.notes', { defaultValue: 'Notes' })}
            <textarea
              value={notes}
              onChange={(e) => setNotes(e.target.value)}
              rows={2}
              className="mt-1 w-full rounded border border-neutral-300 px-2 py-1 text-sm"
            />
          </label>
          <div className="flex gap-2">
            <button
              type="submit"
              disabled={submitAction.isPending}
              className="rounded bg-primary-700 px-3 py-1.5 text-xs font-medium text-white hover:bg-primary-800 disabled:opacity-50"
            >
              {submitAction.isPending ? t('common.saving') : t('common.save')}
            </button>
            <button
              type="button"
              onClick={() => {
                setActionTarget(null);
                setActionType(null);
              }}
              className="rounded border border-neutral-300 bg-white px-3 py-1.5 text-xs text-neutral-700 hover:bg-neutral-100"
            >
              {t('common.cancel')}
            </button>
          </div>
        </form>
      </Modal>

      <Modal
        open={createOpen}
        onClose={() => setCreateOpen(false)}
        title={t('inventory.newProduct', { defaultValue: 'New product' })}
      >
        <form
          className="space-y-3"
          onSubmit={(e) => {
            e.preventDefault();
            createProduct.mutate();
          }}
        >
          <label className="block text-xs text-neutral-600">
            {t('inventory.sku', { defaultValue: 'SKU' })}
            <input
              value={newSku}
              onChange={(e) => setNewSku(e.target.value)}
              required
              className="mt-1 w-full rounded border border-neutral-300 px-2 py-1 text-sm"
            />
          </label>
          <label className="block text-xs text-neutral-600">
            {t('inventory.name', { defaultValue: 'Name' })}
            <input
              value={newName}
              onChange={(e) => setNewName(e.target.value)}
              required
              className="mt-1 w-full rounded border border-neutral-300 px-2 py-1 text-sm"
            />
          </label>
          <label className="block text-xs text-neutral-600">
            {t('inventory.category', { defaultValue: 'Category' })}
            <select
              value={newCategory}
              onChange={(e) => setNewCategory(e.target.value)}
              className="mt-1 w-full rounded border border-neutral-300 px-2 py-1 text-sm"
            >
              <option value="spare">spare</option>
              <option value="consumable">consumable</option>
              <option value="tool">tool</option>
              <option value="equipment">equipment</option>
              <option value="other">other</option>
            </select>
          </label>
          <label className="block text-xs text-neutral-600">
            {t('inventory.unit', { defaultValue: 'Unit' })}
            <select
              value={newUnit}
              onChange={(e) => setNewUnit(e.target.value)}
              className="mt-1 w-full rounded border border-neutral-300 px-2 py-1 text-sm"
            >
              <option value="each">each</option>
              <option value="litre">litre</option>
              <option value="kg">kg</option>
              <option value="metre">metre</option>
              <option value="set">set</option>
            </select>
          </label>
          <label className="block text-xs text-neutral-600">
            {t('inventory.reorderPoint', { defaultValue: 'Reorder point' })}
            <input
              type="number"
              value={newReorder}
              onChange={(e) => setNewReorder(e.target.value)}
              className="mt-1 w-full rounded border border-neutral-300 px-2 py-1 text-sm"
            />
          </label>
          <label className="block text-xs text-neutral-600">
            {t('inventory.notes', { defaultValue: 'Notes' })}
            <textarea
              value={newNotes}
              onChange={(e) => setNewNotes(e.target.value)}
              rows={2}
              className="mt-1 w-full rounded border border-neutral-300 px-2 py-1 text-sm"
            />
          </label>
          <div className="flex gap-2">
            <button
              type="submit"
              disabled={createProduct.isPending}
              className="rounded bg-primary-700 px-3 py-1.5 text-xs font-medium text-white hover:bg-primary-800 disabled:opacity-50"
            >
              {createProduct.isPending ? t('common.saving') : t('common.save')}
            </button>
            <button
              type="button"
              onClick={() => setCreateOpen(false)}
              className="rounded border border-neutral-300 bg-white px-3 py-1.5 text-xs text-neutral-700 hover:bg-neutral-100"
            >
              {t('common.cancel')}
            </button>
          </div>
        </form>
      </Modal>

      <Modal open={csvOpen} onClose={() => { setCsvOpen(false); setCsvPreview(null); }} title={t('inventory.importCsv', { defaultValue: 'Import CSV' })}>
        <div className="space-y-3">
          <p className="text-xs text-neutral-600">
            Columns: sku, name, category, unit, reorder_point, notes. sku and name required.
          </p>
          <input
            type="file"
            accept=".csv"
            onChange={(e) => { setCsvFile(e.target.files?.[0] ?? null); setCsvPreview(null); }}
            className="text-sm"
          />
          <div className="flex gap-2">
            <button
              type="button"
              disabled={!csvFile || importCsv.isPending}
              onClick={() => importCsv.mutate()}
              className="rounded bg-primary-700 px-3 py-1.5 text-xs font-medium text-white hover:bg-primary-800 disabled:opacity-50"
            >
              {importCsv.isPending ? t('common.saving') : t('common.upload', { defaultValue: 'Upload' })}
            </button>
            <button
              type="button"
              disabled={!csvFile}
              onClick={async () => {
                if (!csvFile) return;
                const res = await inventoryApi.importProductsCsv(csvFile, true);
                setCsvPreview(res.data);
              }}
              className="rounded border border-neutral-300 bg-white px-3 py-1.5 text-xs text-neutral-700 hover:bg-neutral-100 disabled:opacity-50"
            >
              Preview
            </button>
            <button
              type="button"
              onClick={() => { setCsvOpen(false); setCsvPreview(null); }}
              className="rounded border border-neutral-300 bg-white px-3 py-1.5 text-xs text-neutral-700 hover:bg-neutral-100"
            >
              {t('common.cancel')}
            </button>
          </div>
          {csvPreview ? (
            <div className="rounded border border-neutral-200 bg-neutral-50 p-2 text-xs">
              <p>Rows: {csvPreview.total_rows} · Valid: {csvPreview.success_count} · Errors: {csvPreview.error_count}</p>
              {csvPreview.errors?.length ? (
                <ul className="mt-1 space-y-0.5 text-danger-700">
                  {csvPreview.errors.map((e: any, idx: number) => <li key={idx}>{JSON.stringify(e)}</li>)}
                </ul>
              ) : null}
            </div>
          ) : null}
        </div>
      </Modal>

      <Modal open={supplierOpen} onClose={() => setSupplierOpen(false)} title={t('inventory.newSupplier', { defaultValue: 'New supplier' })}>
        <form className="space-y-3" onSubmit={(e) => { e.preventDefault(); createSupplierMut.mutate(); }}>
          <label className="block text-xs text-neutral-600">{t('inventory.name', { defaultValue: 'Name' })}
            <input value={supplierName} onChange={(e) => setSupplierName(e.target.value)} required className="mt-1 w-full rounded border border-neutral-300 px-2 py-1 text-sm" />
          </label>
          <label className="block text-xs text-neutral-600">Contact
            <input value={supplierContact} onChange={(e) => setSupplierContact(e.target.value)} className="mt-1 w-full rounded border border-neutral-300 px-2 py-1 text-sm" />
          </label>
          <label className="block text-xs text-neutral-600">Email
            <input type="email" value={supplierEmail} onChange={(e) => setSupplierEmail(e.target.value)} className="mt-1 w-full rounded border border-neutral-300 px-2 py-1 text-sm" />
          </label>
          <label className="block text-xs text-neutral-600">Phone
            <input value={supplierPhone} onChange={(e) => setSupplierPhone(e.target.value)} className="mt-1 w-full rounded border border-neutral-300 px-2 py-1 text-sm" />
          </label>
          <label className="block text-xs text-neutral-600">Address
            <textarea value={supplierAddress} onChange={(e) => setSupplierAddress(e.target.value)} rows={2} className="mt-1 w-full rounded border border-neutral-300 px-2 py-1 text-sm" />
          </label>
          <label className="block text-xs text-neutral-600">Notes
            <textarea value={supplierNotes} onChange={(e) => setSupplierNotes(e.target.value)} rows={2} className="mt-1 w-full rounded border border-neutral-300 px-2 py-1 text-sm" />
          </label>
          <div className="flex gap-2">
            <button type="submit" disabled={createSupplierMut.isPending} className="rounded bg-primary-700 px-3 py-1.5 text-xs font-medium text-white hover:bg-primary-800 disabled:opacity-50">{createSupplierMut.isPending ? t('common.saving') : t('common.save')}</button>
            <button type="button" onClick={() => setSupplierOpen(false)} className="rounded border border-neutral-300 bg-white px-3 py-1.5 text-xs text-neutral-700 hover:bg-neutral-100">{t('common.cancel')}</button>
          </div>
        </form>
      </Modal>

      <Modal open={poOpen} onClose={() => setPoOpen(false)} title={t('inventory.newPo', { defaultValue: 'New purchase order' })}>
        <form className="space-y-3" onSubmit={(e) => { e.preventDefault(); createPoMut.mutate(); }}>
          <label className="block text-xs text-neutral-600">Supplier
            <select value={poSupplier} onChange={(e) => setPoSupplier(e.target.value)} required className="mt-1 w-full rounded border border-neutral-300 px-2 py-1 text-sm">
              <option value="">—</option>
              {supplierList.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}
            </select>
          </label>
          {poLines.map((line, idx) => (
            <div key={idx} className="grid grid-cols-4 gap-2">
              <select value={line.product} onChange={(e) => { const next = [...poLines]; next[idx].product = e.target.value; setPoLines(next); }} className="rounded border border-neutral-300 px-2 py-1 text-sm">
                <option value="">product</option>
                {productList.map((p) => <option key={p.id} value={p.id}>{p.sku}</option>)}
              </select>
              <input value={line.qty} onChange={(e) => { const next = [...poLines]; next[idx].qty = e.target.value; setPoLines(next); }} placeholder="qty" className="rounded border border-neutral-300 px-2 py-1 text-sm" />
              <input value={line.unitCost} onChange={(e) => { const next = [...poLines]; next[idx].unitCost = e.target.value; setPoLines(next); }} placeholder="unit cost" className="rounded border border-neutral-300 px-2 py-1 text-sm" />
              <input value={line.taxRate} onChange={(e) => { const next = [...poLines]; next[idx].taxRate = e.target.value; setPoLines(next); }} placeholder="tax %" className="rounded border border-neutral-300 px-2 py-1 text-sm" />
            </div>
          ))}
          <button type="button" onClick={() => setPoLines([...poLines, { product: '', qty: '1', unitCost: '0.00', taxRate: '0' }])} className="text-xs text-primary-700">+ line</button>
          <label className="block text-xs text-neutral-600">Notes
            <textarea value={poNotes} onChange={(e) => setPoNotes(e.target.value)} rows={2} className="mt-1 w-full rounded border border-neutral-300 px-2 py-1 text-sm" />
          </label>
          <div className="flex gap-2">
            <button type="submit" disabled={createPoMut.isPending} className="rounded bg-primary-700 px-3 py-1.5 text-xs font-medium text-white hover:bg-primary-800 disabled:opacity-50">{createPoMut.isPending ? t('common.saving') : t('common.save')}</button>
            <button type="button" onClick={() => setPoOpen(false)} className="rounded border border-neutral-300 bg-white px-3 py-1.5 text-xs text-neutral-700 hover:bg-neutral-100">{t('common.cancel')}</button>
          </div>
        </form>
      </Modal>

      <Modal open={poActionTarget !== null && poAction !== null} onClose={() => { setPoActionTarget(null); setPoAction(null); setCancelReason(''); setPoReceiveQtys({}); }} title={t('inventory.poAction', { defaultValue: 'Purchase order action' })}>
        <div className="space-y-3">
          {poAction === 'cancel' ? (
            <label className="block text-xs text-neutral-600">Reason
              <textarea value={cancelReason} onChange={(e) => setCancelReason(e.target.value)} rows={2} className="mt-1 w-full rounded border border-neutral-300 px-2 py-1 text-sm" />
            </label>
          ) : poAction === 'receive' ? (
            <div className="space-y-2">
              <div className="flex gap-2">
                <button type="button" onClick={() => { const q: Record<number, string> = {}; poActionTarget?.lines.forEach((l) => { q[l.id] = String(l.qty_ordered - l.qty_received); }); setPoReceiveQtys(q); }} className="rounded border border-neutral-300 bg-white px-2 py-1 text-xs">Receive all</button>
                <button type="button" onClick={() => { const q: Record<number, string> = {}; poActionTarget?.lines.forEach((l) => { q[l.id] = '0'; }); setPoReceiveQtys(q); }} className="rounded border border-neutral-300 bg-white px-2 py-1 text-xs">Receive none</button>
              </div>
              {poActionTarget?.lines.map((l) => (
                <label key={l.id} className="block text-xs text-neutral-600">
                  {l.product_sku} (remaining {l.qty_ordered - l.qty_received})
                  <input
                    type="number"
                    value={poReceiveQtys[l.id] ?? ''}
                    onChange={(e) => setPoReceiveQtys({ ...poReceiveQtys, [l.id]: e.target.value })}
                    className="mt-1 w-full rounded border border-neutral-300 px-2 py-1 text-sm"
                  />
                </label>
              ))}
            </div>
          ) : (
            <p className="text-sm text-neutral-600">Confirm {poAction}?</p>
          )}
          <div className="flex gap-2">
            <button type="button" disabled={poActionMut.isPending} onClick={() => poActionMut.mutate()} className="rounded bg-primary-700 px-3 py-1.5 text-xs font-medium text-white hover:bg-primary-800 disabled:opacity-50">{poActionMut.isPending ? t('common.saving') : t('common.confirm', { defaultValue: 'Confirm' })}</button>
            <button type="button" onClick={() => { setPoActionTarget(null); setPoAction(null); }} className="rounded border border-neutral-300 bg-white px-3 py-1.5 text-xs text-neutral-700 hover:bg-neutral-100">{t('common.cancel')}</button>
          </div>
        </div>
      </Modal>

      <Modal open={editProduct !== null} onClose={() => setEditProduct(null)} title="Edit product">
        <form className="space-y-3" onSubmit={async (e) => { e.preventDefault(); if (!editProduct) return; await inventoryApi.updateProduct(editProduct.id, { sku: editProductFields.sku, name: editProductFields.name, category: editProductFields.category as any, unit: editProductFields.unit, reorder_point: parseInt(editProductFields.reorder_point, 10) || 0, notes: editProductFields.notes, is_active: editProductFields.is_active }); setEditProduct(null); invalidate(); }}>
          <label className="block text-xs text-neutral-600">SKU<input value={editProductFields.sku} onChange={(e) => setEditProductFields({ ...editProductFields, sku: e.target.value })} className="mt-1 w-full rounded border border-neutral-300 px-2 py-1 text-sm" /></label>
          <label className="block text-xs text-neutral-600">Name<input value={editProductFields.name} onChange={(e) => setEditProductFields({ ...editProductFields, name: e.target.value })} className="mt-1 w-full rounded border border-neutral-300 px-2 py-1 text-sm" /></label>
          <label className="block text-xs text-neutral-600">Category<select value={editProductFields.category} onChange={(e) => setEditProductFields({ ...editProductFields, category: e.target.value })} className="mt-1 w-full rounded border border-neutral-300 px-2 py-1 text-sm"><option value="spare">spare</option><option value="consumable">consumable</option><option value="tool">tool</option><option value="equipment">equipment</option><option value="other">other</option></select></label>
          <label className="block text-xs text-neutral-600">Unit<select value={editProductFields.unit} onChange={(e) => setEditProductFields({ ...editProductFields, unit: e.target.value })} className="mt-1 w-full rounded border border-neutral-300 px-2 py-1 text-sm"><option value="each">each</option><option value="litre">litre</option><option value="kg">kg</option><option value="metre">metre</option><option value="set">set</option></select></label>
          <label className="block text-xs text-neutral-600">Reorder point<input type="number" value={editProductFields.reorder_point} onChange={(e) => setEditProductFields({ ...editProductFields, reorder_point: e.target.value })} className="mt-1 w-full rounded border border-neutral-300 px-2 py-1 text-sm" /></label>
          <label className="block text-xs text-neutral-600">Notes<textarea value={editProductFields.notes} onChange={(e) => setEditProductFields({ ...editProductFields, notes: e.target.value })} rows={2} className="mt-1 w-full rounded border border-neutral-300 px-2 py-1 text-sm" /></label>
          <label className="flex items-center gap-2 text-xs text-neutral-600"><input type="checkbox" checked={editProductFields.is_active} onChange={(e) => setEditProductFields({ ...editProductFields, is_active: e.target.checked })} />Active</label>
          <div className="flex gap-2"><button type="submit" className="rounded bg-primary-700 px-3 py-1.5 text-xs font-medium text-white">Save</button><button type="button" onClick={() => setEditProduct(null)} className="rounded border border-neutral-300 bg-white px-3 py-1.5 text-xs">Cancel</button></div>
        </form>
      </Modal>

      <Modal open={editSupplier !== null} onClose={() => setEditSupplier(null)} title="Edit supplier">
        <form className="space-y-3" onSubmit={async (e) => { e.preventDefault(); if (!editSupplier) return; await inventoryApi.updateSupplier(editSupplier.id, editSupplierFields); setEditSupplier(null); invalidate(); }}>
          <label className="block text-xs text-neutral-600">Name<input value={editSupplierFields.name} onChange={(e) => setEditSupplierFields({ ...editSupplierFields, name: e.target.value })} required className="mt-1 w-full rounded border border-neutral-300 px-2 py-1 text-sm" /></label>
          <label className="block text-xs text-neutral-600">Contact<input value={editSupplierFields.contact} onChange={(e) => setEditSupplierFields({ ...editSupplierFields, contact: e.target.value })} className="mt-1 w-full rounded border border-neutral-300 px-2 py-1 text-sm" /></label>
          <label className="block text-xs text-neutral-600">Email<input type="email" value={editSupplierFields.email} onChange={(e) => setEditSupplierFields({ ...editSupplierFields, email: e.target.value })} className="mt-1 w-full rounded border border-neutral-300 px-2 py-1 text-sm" /></label>
          <label className="block text-xs text-neutral-600">Phone<input value={editSupplierFields.phone} onChange={(e) => setEditSupplierFields({ ...editSupplierFields, phone: e.target.value })} className="mt-1 w-full rounded border border-neutral-300 px-2 py-1 text-sm" /></label>
          <label className="block text-xs text-neutral-600">Address<textarea value={editSupplierFields.address} onChange={(e) => setEditSupplierFields({ ...editSupplierFields, address: e.target.value })} rows={2} className="mt-1 w-full rounded border border-neutral-300 px-2 py-1 text-sm" /></label>
          <label className="block text-xs text-neutral-600">Notes<textarea value={editSupplierFields.notes} onChange={(e) => setEditSupplierFields({ ...editSupplierFields, notes: e.target.value })} rows={2} className="mt-1 w-full rounded border border-neutral-300 px-2 py-1 text-sm" /></label>
          <label className="flex items-center gap-2 text-xs text-neutral-600"><input type="checkbox" checked={editSupplierFields.is_active} onChange={(e) => setEditSupplierFields({ ...editSupplierFields, is_active: e.target.checked })} />Active</label>
          <div className="flex gap-2"><button type="submit" className="rounded bg-primary-700 px-3 py-1.5 text-xs font-medium text-white">Save</button><button type="button" onClick={() => setEditSupplier(null)} className="rounded border border-neutral-300 bg-white px-3 py-1.5 text-xs">Cancel</button></div>
        </form>
      </Modal>

      <Modal open={editPo !== null} onClose={() => setEditPo(null)} title="Edit purchase order">
        <form className="space-y-3" onSubmit={async (e) => { e.preventDefault(); if (!editPo) return; await inventoryApi.updatePurchaseOrder(editPo.id, { supplier: parseInt(editPoSupplier, 10), notes: editPoNotes, lines: editPoLines.filter((l) => l.product).map((l) => ({ product: parseInt(l.product, 10), qty_ordered: parseInt(l.qty, 10) || 1, unit_cost: l.unitCost || '0.00', tax_rate: l.taxRate || '0' })) }); setEditPo(null); invalidate(); }}>
          <label className="block text-xs text-neutral-600">Supplier<select value={editPoSupplier} onChange={(e) => setEditPoSupplier(e.target.value)} className="mt-1 w-full rounded border border-neutral-300 px-2 py-1 text-sm"><option value="">—</option>{supplierList.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}</select></label>
          {editPoLines.map((line, idx) => (
            <div key={idx} className="grid grid-cols-5 gap-2">
              <select value={line.product} onChange={(e) => { const next = [...editPoLines]; next[idx].product = e.target.value; setEditPoLines(next); }} className="rounded border border-neutral-300 px-2 py-1 text-sm"><option value="">product</option>{productList.map((p) => <option key={p.id} value={p.id}>{p.sku}</option>)}</select>
              <input value={line.qty} onChange={(e) => { const next = [...editPoLines]; next[idx].qty = e.target.value; setEditPoLines(next); }} placeholder="qty" className="rounded border border-neutral-300 px-2 py-1 text-sm" />
              <input value={line.unitCost} onChange={(e) => { const next = [...editPoLines]; next[idx].unitCost = e.target.value; setEditPoLines(next); }} placeholder="unit cost" className="rounded border border-neutral-300 px-2 py-1 text-sm" />
              <input value={line.taxRate} onChange={(e) => { const next = [...editPoLines]; next[idx].taxRate = e.target.value; setEditPoLines(next); }} placeholder="tax %" className="rounded border border-neutral-300 px-2 py-1 text-sm" />
              <button type="button" onClick={() => setEditPoLines(editPoLines.filter((_, i) => i !== idx))} className="rounded border border-neutral-300 bg-white px-2 py-1 text-xs text-danger-700">Remove</button>
            </div>
          ))}
          <button type="button" onClick={() => setEditPoLines([...editPoLines, { product: '', qty: '1', unitCost: '0.00', taxRate: '0' }])} className="text-xs text-primary-700">+ line</button>
          <label className="block text-xs text-neutral-600">Notes<textarea value={editPoNotes} onChange={(e) => setEditPoNotes(e.target.value)} rows={2} className="mt-1 w-full rounded border border-neutral-300 px-2 py-1 text-sm" /></label>
          <div className="flex gap-2"><button type="submit" className="rounded bg-primary-700 px-3 py-1.5 text-xs font-medium text-white">Save</button><button type="button" onClick={() => setEditPo(null)} className="rounded border border-neutral-300 bg-white px-3 py-1.5 text-xs">Cancel</button></div>
        </form>
      </Modal>

    </div>
  );
}
