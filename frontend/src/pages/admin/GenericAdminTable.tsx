/**
 * GenericAdminTable — config-driven CRUD table for any admin model.
 *
 * Renders a searchable, sortable table with create/edit/delete modals
 * based on a ModelConfig definition.
 */
import { useState, useCallback } from 'react';
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import {
  adminList, adminCreate, adminPatch, adminDelete, adminListAll,
  type AdminListParams,
} from '@/api/admin';
import { unpackList, totalCount } from '@/api/pagination';
import { Modal } from '@/components/Modal';
import type { ModelConfig, FieldConfig } from './AdminConfig';

// ---------------------------------------------------------------------------
// Table Component
// ---------------------------------------------------------------------------

interface Props {
  config: ModelConfig;
}

export function GenericAdminTable({ config }: Props) {
  const queryClient = useQueryClient();
  const [search, setSearch] = useState('');
  const [ordering, setOrdering] = useState('');
  const [page, setPage] = useState(1);
  const [editing, setEditing] = useState<any | null>(null);
  const [creating, setCreating] = useState(false);
  const [filterValues, setFilterValues] = useState<Record<string, any>>({});
  const PAGE_SIZE = 25;

  const params: AdminListParams = {
    search: search || undefined,
    ordering: ordering || undefined,
    page,
    page_size: PAGE_SIZE,
    ...filterValues,
  };

  const { data, isLoading } = useQuery({
    queryKey: [config.endpoint, params],
    queryFn: () => adminList(config.endpoint, params),
  });

  const items = unpackList(data);
  const total = totalCount(data);
  const totalPages = Math.ceil(total / PAGE_SIZE);

  // Mutations
  const createMut = useMutation({
    mutationFn: (values: Record<string, any>) => adminCreate(config.endpoint, values),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: [config.endpoint] });
      setCreating(false);
    },
  });

  const updateMut = useMutation({
    mutationFn: ({ id, values }: { id: number; values: Record<string, any> }) =>
      adminPatch(config.endpoint, id, values),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: [config.endpoint] });
      setEditing(null);
    },
  });

  const deleteMut = useMutation({
    mutationFn: (id: number) => adminDelete(config.endpoint, id),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: [config.endpoint] });
    },
  });

  const handleDelete = useCallback((row: any) => {
    if (window.confirm(`Delete this ${config.label}?`)) {
      deleteMut.mutate(row.id);
    }
  }, [config.label, deleteMut]);

  const toggleSort = (key: string) => {
    if (ordering === key) setOrdering(`-${key}`);
    else if (ordering === `-${key}`) setOrdering('');
    else setOrdering(key);
    setPage(1);
  };

  return (
    <div>
      {/* Toolbar */}
      <div className="flex items-center gap-3 mb-4">
        <input
          type="text"
          placeholder={`Search ${config.labelPlural.toLowerCase()}...`}
          value={search}
          onChange={(e) => { setSearch(e.target.value); setPage(1); }}
          className="flex-1 max-w-sm px-3 py-2 text-sm border border-neutral-300 rounded-md focus:outline-none focus:ring-2 focus:ring-primary-500 focus:border-primary-500"
        />
        {/* Filters */}
        {config.filters?.map((f) => (
          <select
            key={f.key}
            value={filterValues[f.key] || ''}
            onChange={(e) => { setFilterValues((p) => ({ ...p, [f.key]: e.target.value || undefined })); setPage(1); }}
            className="text-sm border border-neutral-300 rounded-md px-2 py-2"
          >
            <option value="">{f.label}</option>
            {f.options?.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
          </select>
        ))}
        {config.canCreate !== false && !config.readOnly && (
          <button
            onClick={() => setCreating(true)}
            className="px-4 py-2 text-sm font-medium text-white bg-primary-600 hover:bg-primary-700 rounded-md transition-colors"
          >
            + Add {config.label}
          </button>
        )}
      </div>

      {/* Table */}
      <div className="bg-white border border-neutral-200 rounded-lg overflow-hidden">
        <table className="w-full text-sm">
          <thead>
            <tr className="bg-neutral-50 border-b border-neutral-200">
              {config.columns.map((col) => (
                <th
                  key={col.key}
                  onClick={() => col.sortable !== false && toggleSort(col.key)}
                  className={`px-4 py-3 text-left text-xs font-medium text-neutral-500 uppercase tracking-wider ${col.sortable !== false ? 'cursor-pointer hover:text-neutral-700 select-none' : ''} ${col.width || ''}`}
                >
                  <span className="flex items-center gap-1">
                    {col.label}
                    {col.sortable !== false && ordering === col.key && <span>↑</span>}
                    {col.sortable !== false && ordering === `-${col.key}` && <span>↓</span>}
                  </span>
                </th>
              ))}
              {!config.readOnly && <th className="px-4 py-3 text-right text-xs font-medium text-neutral-500 uppercase w-24">Actions</th>}
            </tr>
          </thead>
          <tbody className="divide-y divide-neutral-100">
            {isLoading ? (
              <tr><td colSpan={config.columns.length + 1} className="px-4 py-8 text-center text-neutral-500">Loading...</td></tr>
            ) : items.length === 0 ? (
              <tr><td colSpan={config.columns.length + 1} className="px-4 py-8 text-center text-neutral-500">No records found.</td></tr>
            ) : items.map((row: any) => (
              <tr key={row.id} className="hover:bg-neutral-50 transition-colors">
                {config.columns.map((col) => (
                  <td key={col.key} className="px-4 py-3 text-neutral-900">
                    {col.render ? col.render(row[col.key], row) : (row[col.key] ?? '—')}
                  </td>
                ))}
                {!config.readOnly && (
                  <td className="px-4 py-3 text-right">
                    <div className="flex items-center justify-end gap-2">
                      {config.canEdit !== false && (
                        <button onClick={() => setEditing(row)} className="text-xs text-primary-600 hover:text-primary-800">Edit</button>
                      )}
                      {config.canDelete !== false && (
                        <button onClick={() => handleDelete(row)} className="text-xs text-red-600 hover:text-red-800">Delete</button>
                      )}
                    </div>
                  </td>
                )}
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      {/* Pagination */}
      {totalPages > 1 && (
        <div className="flex items-center justify-between mt-4 text-sm text-neutral-500">
          <span>{total} total records</span>
          <div className="flex items-center gap-2">
            <button
              disabled={page <= 1}
              onClick={() => setPage((p) => p - 1)}
              className="px-3 py-1 border border-neutral-300 rounded-md disabled:opacity-50 disabled:cursor-not-allowed hover:bg-neutral-50"
            >
              Previous
            </button>
            <span>Page {page} of {totalPages}</span>
            <button
              disabled={page >= totalPages}
              onClick={() => setPage((p) => p + 1)}
              className="px-3 py-1 border border-neutral-300 rounded-md disabled:opacity-50 disabled:cursor-not-allowed hover:bg-neutral-50"
            >
              Next
            </button>
          </div>
        </div>
      )}

      {/* Create Modal */}
      {creating && (
        <AdminFormModal
          config={config}
          onClose={() => setCreating(false)}
          onSave={(values) => createMut.mutate(values)}
          saving={createMut.isPending}
          error={createMut.error as any}
        />
      )}

      {/* Edit Modal */}
      {editing && (
        <AdminFormModal
          config={config}
          initialData={editing}
          onClose={() => setEditing(null)}
          onSave={(values) => updateMut.mutate({ id: editing.id, values })}
          saving={updateMut.isPending}
          error={updateMut.error as any}
        />
      )}
    </div>
  );
}

// ---------------------------------------------------------------------------
// Form Modal (Create / Edit)
// ---------------------------------------------------------------------------

interface FormProps {
  config: ModelConfig;
  initialData?: any;
  onClose: () => void;
  onSave: (values: Record<string, any>) => void;
  saving: boolean;
  error?: any;
}

function AdminFormModal({ config, initialData, onClose, onSave, saving, error }: FormProps) {
  const [values, setValues] = useState<Record<string, any>>(() => {
    const init: Record<string, any> = {};
    for (const f of config.fields) {
      if (initialData) {
        // For FK fields, the initialData has the nested object — we need the ID
        const rawVal = initialData[f.key];
        init[f.key] = rawVal && typeof rawVal === 'object' && rawVal.id !== undefined ? rawVal.id : (rawVal ?? '');
      } else {
        init[f.key] = f.defaultValue ?? '';
      }
    }
    return init;
  });

  const [validationError, setValidationError] = useState('');

  const handleChange = (key: string, value: any) => {
    setValues((prev) => ({ ...prev, [key]: value }));
  };

  const isEdit = !!initialData;

  const handleSave = () => {
    // Client-side required check
    const missing = config.fields.filter(
      (f) => f.required && (values[f.key] === '' || values[f.key] === undefined || values[f.key] === null)
    );
    if (missing.length) {
      setValidationError(`Please fill in: ${missing.map((f) => f.label).join(', ')}.`);
      return;
    }
    setValidationError('');
    // Strip empty strings — optional fields left blank (e.g. choice fields
    // like enrollment_source) must be omitted, not sent as '', or DRF
    // rejects the whole payload with a 400.
    const payload = Object.fromEntries(
      Object.entries(values).filter(([, v]) => v !== '')
    );
    onSave(payload);
  };

  return (
    <Modal open onClose={onClose} title={`${isEdit ? 'Edit' : 'New'} ${config.label}`}>
      <div className="space-y-4">
        {config.fields.map((field) => (
          <FormField
            key={field.key}
            field={field}
            value={values[field.key]}
            onChange={(v) => handleChange(field.key, v)}
          />
        ))}

        {validationError && (
          <div className="p-3 bg-amber-50 border border-amber-200 rounded-md text-sm text-amber-800">
            {validationError}
          </div>
        )}
        {error && (
          <div className="p-3 bg-red-50 border border-red-200 rounded-md text-sm text-red-700">
            {error?.response?.data?.detail || error?.message || 'An error occurred.'}
          </div>
        )}

        <div className="flex justify-end gap-3 pt-2 border-t border-neutral-200">
          <button onClick={onClose} className="px-4 py-2 text-sm border border-neutral-300 rounded-md hover:bg-neutral-50">
            Cancel
          </button>
          <button
            onClick={handleSave}
            disabled={saving}
            className="px-4 py-2 text-sm font-medium text-white bg-primary-600 hover:bg-primary-700 rounded-md disabled:opacity-50"
          >
            {saving ? 'Saving...' : isEdit ? 'Save Changes' : `Create ${config.label}`}
          </button>
        </div>
      </div>
    </Modal>
  );
}

// ---------------------------------------------------------------------------
// Form Field — renders the correct input for each field type
// ---------------------------------------------------------------------------

interface FieldProps {
  field: FieldConfig;
  value: any;
  onChange: (v: any) => void;
}

function FormField({ field, value, onChange }: FieldProps) {
  // FK fields need to load options
  return (
    <div>
      <label className="block text-sm font-medium text-neutral-700 mb-1">
        {field.label} {field.required && <span className="text-red-500">*</span>}
      </label>
      {field.type === 'fk' && field.fkEndpoint ? (
        <FKSelect field={field} value={value} onChange={onChange} />
      ) : field.type === 'checkbox' ? (
        <label className="flex items-center gap-2 cursor-pointer">
          <input
            type="checkbox"
            checked={!!value}
            onChange={(e) => onChange(e.target.checked)}
            className="w-4 h-4 text-primary-600 border-neutral-300 rounded"
          />
          <span className="text-sm text-neutral-600">{field.label}</span>
        </label>
      ) : field.type === 'textarea' ? (
        <textarea
          value={value || ''}
          onChange={(e) => onChange(e.target.value)}
          placeholder={field.placeholder}
          rows={3}
          className="w-full px-3 py-2 text-sm border border-neutral-300 rounded-md focus:outline-none focus:ring-2 focus:ring-primary-500 focus:border-primary-500"
        />
      ) : field.type === 'select' ? (
        <select
          value={value || ''}
          onChange={(e) => onChange(e.target.value)}
          className="w-full px-3 py-2 text-sm border border-neutral-300 rounded-md focus:outline-none focus:ring-2 focus:ring-primary-500"
        >
          <option value="">— Select —</option>
          {field.options?.map(([v, l]) => (
            <option key={v} value={v}>{l}</option>
          ))}
        </select>
      ) : (
        <input
          type={field.type === 'number' ? 'number' : field.type === 'email' ? 'email' : field.type === 'date' ? 'date' : 'text'}
          value={value ?? ''}
          onChange={(e) => onChange(field.type === 'number' ? (e.target.value ? Number(e.target.value) : '') : e.target.value)}
          placeholder={field.placeholder}
          readOnly={field.readOnly}
          className="w-full px-3 py-2 text-sm border border-neutral-300 rounded-md focus:outline-none focus:ring-2 focus:ring-primary-500 focus:border-primary-500 disabled:bg-neutral-50"
        />
      )}
    </div>
  );
}

// ---------------------------------------------------------------------------
// FK Select — loads options from an API endpoint
// ---------------------------------------------------------------------------

function FKSelect({ field, value, onChange }: { field: FieldConfig; value: any; onChange: (v: any) => void }) {
  const { data, isLoading } = useQuery({
    queryKey: ['admin-fk', field.fkEndpoint],
    queryFn: () => adminListAll<{ id: number; [key: string]: any }>(field.fkEndpoint!),
    staleTime: 60_000,
  });

  const options = data || [];
  const labelField = field.fkLabel || 'name';

  return (
    <select
      value={value || ''}
      onChange={(e) => onChange(e.target.value ? Number(e.target.value) : '')}
      disabled={isLoading}
      className="w-full px-3 py-2 text-sm border border-neutral-300 rounded-md focus:outline-none focus:ring-2 focus:ring-primary-500"
    >
      <option value="">{isLoading ? 'Loading...' : '— Select —'}</option>
      {options.map((opt) => (
        <option key={opt.id} value={opt.id}>{opt[labelField] || opt.name || opt.email || `#${opt.id}`}</option>
      ))}
    </select>
  );
}
