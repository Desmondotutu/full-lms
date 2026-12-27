import { useState } from 'react';
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import { institutionsApi, departmentsApi, programsApi, sessionsApi, termsApi } from '@/api/reference';
import { Modal } from '@/components/Modal';
import { useRoles } from '@/hooks/useRoles';
import { useInvalidateTerms, useTerms } from '@/hooks/useTerms';
import { unpackList } from '@/api/pagination';
import type { Institution, Department, Program, AcademicSession, Term } from '@/types/models';

type Tab = 'institutions' | 'departments' | 'programs' | 'sessions' | 'terms';

// Mirrors academic.models.institution.Program.PROGRAM_TYPE_CHOICES
const PROGRAM_TYPE_OPTIONS: [string, string][] = [
  ['certificate', 'Certificate'],
  ['diploma', 'Diploma'],
  ['associate', 'Associate Degree'],
  ['bachelor', "Bachelor's Degree"],
  ['master', "Master's Degree"],
  ['doctorate', 'Doctorate'],
  ['professional', 'Professional'],
  ['non_degree', 'Non-Degree'],
  ['cbta', 'CBTA-Based'],
];

export function ReferenceData() {
  const { hasAnyRole } = useRoles();
  // Writes need TENANT_MANAGE (core_platform.rbac): institution_admin and
  // platform_admin (the super role). Union Rule via useRoles — any held
  // role qualifies, not only the primary one.
  const canManage = hasAnyRole(['institution_admin', 'platform_admin']);
  const [tab, setTab] = useState<Tab>('institutions');

  if (!canManage) {
    return (
      <div className="p-12 text-center text-neutral-500">
        You need administrator access to manage reference data.
      </div>
    );
  }

  return (
    <div>
      <h1 className="text-2xl font-bold text-neutral-900 mb-6">Reference Data Management</h1>

      <div className="flex gap-0 border-b border-neutral-200 mb-6">
        {([
          { key: 'institutions', label: 'Institutions' },
          { key: 'departments', label: 'Departments' },
          { key: 'programs', label: 'Programs' },
          { key: 'sessions', label: 'Sessions' },
          { key: 'terms', label: 'Terms' },
        ] as const).map(({ key, label }) => (
          <button
            key={key}
            onClick={() => setTab(key)}
            className={`px-4 py-2.5 text-sm font-medium border-b-2 transition-colors ${
              tab === key
                ? 'border-primary-600 text-primary-700'
                : 'border-transparent text-neutral-500 hover:text-neutral-700'
            }`}
          >
            {label}
          </button>
        ))}
      </div>

      {tab === 'institutions' && <InstitutionsTab />}
      {tab === 'departments' && <DepartmentsTab />}
      {tab === 'programs' && <ProgramsTab />}
      {tab === 'sessions' && <SessionsTab />}
      {tab === 'terms' && <TermsTab />}
    </div>
  );
}

// ── Generic pattern for each tab ─────────────────────────────────

function useTabData<T>(queryKey: string, fetchFn: () => Promise<{ data: any }>) {
  const query = useQuery({
    queryKey: [queryKey],
    queryFn: async () => {
      const res = await fetchFn();
      return unpackList(res.data) as T[];
    },
  });
  // These keys are shared with other screens that disagree about what to
  // cache: CourseForm stores the RAW paginated response under
  // ['institutions'] / ['departments'] while this page (and
  // TrainingPrograms) store the unpacked array. React Query dedupes by
  // key alone, so arriving here right after Courses rendered the cached
  // {count, results} object as `rows` and CrudSection died on
  // `rows.map is not a function` before the background refetch could
  // replace it. Normalise at render time — unpackList accepts both
  // shapes — so the cached shape can never crash this page, whoever
  // wrote it. (Same hazard useTerms documents for ['terms'].)
  return { ...query, data: unpackList<T>(query.data as any) };
}

// ── Institutions ─────────────────────────────────────────────────

function InstitutionsTab() {
  const queryClient = useQueryClient();
  const { data, isLoading } = useTabData<Institution>('institutions', () => institutionsApi.list({}));
  const [showForm, setShowForm] = useState(false);
  const [editing, setEditing] = useState<Institution | null>(null);
  const [form, setForm] = useState<Partial<Institution>>({});

  const deleteMutation = useMutation({
    mutationFn: (id: number) => institutionsApi.delete(id),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['institutions'] }),
  });

  return (
    <CrudSection
      title="Institutions"
      rows={data ?? []}
      isLoading={isLoading}
      columns={['name', 'short_name', 'email', 'is_active']}
      onAdd={() => { setEditing(null); setForm({}); setShowForm(true); }}
      onEdit={(inst) => { setEditing(inst); setForm(inst); setShowForm(true); }}
      onDelete={(id) => { if (confirm('Delete?')) deleteMutation.mutate(id); }}
    >
      <Modal open={showForm} onClose={() => setShowForm(false)} title={editing ? 'Edit Institution' : 'New Institution'}>
        <FormGrid onSubmit={() => {
          const payload = { ...form };
          if (editing) institutionsApi.update(editing.id, payload);
          else institutionsApi.create(payload);
        }} onSuccess={() => { queryClient.invalidateQueries({ queryKey: ['institutions'] }); setShowForm(false); }}>
          <Field label="Name *">
            <input className="input" value={form.name ?? ''} onChange={(e) => setForm({ ...form, name: e.target.value })} />
          </Field>
          <Field label="Short Name">
            <input className="input" value={form.short_name ?? ''} onChange={(e) => setForm({ ...form, short_name: e.target.value })} />
          </Field>
          <Field label="Email">
            <input className="input" type="email" value={form.email ?? ''} onChange={(e) => setForm({ ...form, email: e.target.value })} />
          </Field>
          <Field label="Phone">
            <input className="input" value={form.phone ?? ''} onChange={(e) => setForm({ ...form, phone: e.target.value })} />
          </Field>
          <Field label="Website">
            <input className="input" value={form.website ?? ''} onChange={(e) => setForm({ ...form, website: e.target.value })} />
          </Field>
          <Field label="Max Credit Hours/Term">
            <input className="input" type="number" value={form.max_credit_hours_per_term ?? 18} onChange={(e) => setForm({ ...form, max_credit_hours_per_term: Number(e.target.value) })} />
          </Field>
          <Field label="Min Credit Hours (Full-time)">
            <input className="input" type="number" value={form.min_credit_hours_full_time ?? 12} onChange={(e) => setForm({ ...form, min_credit_hours_full_time: Number(e.target.value) })} />
          </Field>
        </FormGrid>
      </Modal>
    </CrudSection>
  );
}

// ── Departments ──────────────────────────────────────────────────

function DepartmentsTab() {
  const queryClient = useQueryClient();
  const { data, isLoading } = useTabData<Department>('departments', () => departmentsApi.list({}));
  const [showForm, setShowForm] = useState(false);
  const [editing, setEditing] = useState<Department | null>(null);
  const [form, setForm] = useState<Partial<Department>>({});

  const deleteMutation = useMutation({
    mutationFn: (id: number) => departmentsApi.delete(id),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['departments'] }),
  });

  return (
    <CrudSection
      title="Departments"
      rows={data ?? []}
      isLoading={isLoading}
      columns={['name', 'code', 'institution_name', 'head_name', 'is_active']}
      onAdd={() => { setEditing(null); setForm({}); setShowForm(true); }}
      onEdit={(dept) => { setEditing(dept); setForm(dept); setShowForm(true); }}
      onDelete={(id) => { if (confirm('Delete?')) deleteMutation.mutate(id); }}
    >
      <Modal open={showForm} onClose={() => setShowForm(false)} title={editing ? 'Edit Department' : 'New Department'}>
        <FormGrid onSubmit={() => {
          const payload = { ...form, institution: form.institution ?? 1 };
          if (editing) departmentsApi.update(editing.id, payload);
          else departmentsApi.create(payload);
        }} onSuccess={() => { queryClient.invalidateQueries({ queryKey: ['departments'] }); setShowForm(false); }}>
          <Field label="Name *">
            <input className="input" value={form.name ?? ''} onChange={(e) => setForm({ ...form, name: e.target.value })} />
          </Field>
          <Field label="Code *">
            <input className="input" value={form.code ?? ''} onChange={(e) => setForm({ ...form, code: e.target.value })} />
          </Field>
          <Field label="Institution ID">
            <input className="input" type="number" value={form.institution ?? 1} onChange={(e) => setForm({ ...form, institution: Number(e.target.value) })} />
          </Field>
        </FormGrid>
      </Modal>
    </CrudSection>
  );
}

// ── Programs ─────────────────────────────────────────────────────

function ProgramsTab() {
  const queryClient = useQueryClient();
  const { data, isLoading } = useTabData<Program>('programs', () => programsApi.list({}));
  const [showForm, setShowForm] = useState(false);
  const [editing, setEditing] = useState<Program | null>(null);
  const [form, setForm] = useState<Partial<Program>>({});

  const deleteMutation = useMutation({
    mutationFn: (id: number) => programsApi.delete(id),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['programs'] }),
  });

  return (
    <CrudSection
      title="Programs"
      rows={data ?? []}
      isLoading={isLoading}
      columns={['name', 'code', 'department_name', 'program_type', 'total_credits_required', 'is_active']}
      onAdd={() => { setEditing(null); setForm({}); setShowForm(true); }}
      onEdit={(prog) => { setEditing(prog); setForm(prog); setShowForm(true); }}
      onDelete={(id) => { if (confirm('Delete?')) deleteMutation.mutate(id); }}
    >
      <Modal open={showForm} onClose={() => setShowForm(false)} title={editing ? 'Edit Program' : 'New Program'}>
        <FormGrid onSubmit={() => {
          const payload = { ...form, institution: form.institution ?? 1 };
          if (editing) programsApi.update(editing.id, payload);
          else programsApi.create(payload);
        }} onSuccess={() => { queryClient.invalidateQueries({ queryKey: ['programs'] }); setShowForm(false); }}>
          <Field label="Name *">
            <input className="input" value={form.name ?? ''} onChange={(e) => setForm({ ...form, name: e.target.value })} />
          </Field>
          <Field label="Code *">
            <input className="input" value={form.code ?? ''} onChange={(e) => setForm({ ...form, code: e.target.value })} />
          </Field>
          <Field label="Program Type *">
            <select className="input" value={form.program_type ?? ''} onChange={(e) => setForm({ ...form, program_type: e.target.value })}>
              <option value="">— Select type —</option>
              {PROGRAM_TYPE_OPTIONS.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
            </select>
          </Field>
          <div className="grid grid-cols-2 gap-4">
            <Field label="Total Credits">
              <input className="input" type="number" value={form.total_credits_required ?? 120} onChange={(e) => setForm({ ...form, total_credits_required: Number(e.target.value) })} />
            </Field>
            <Field label="Core Credits">
              <input className="input" type="number" value={form.core_credits_required ?? 60} onChange={(e) => setForm({ ...form, core_credits_required: Number(e.target.value) })} />
            </Field>
          </div>
        </FormGrid>
      </Modal>
    </CrudSection>
  );
}

// ── Sessions ─────────────────────────────────────────────────────

function SessionsTab() {
  const queryClient = useQueryClient();
  const { data, isLoading } = useTabData<AcademicSession>('sessions', () => sessionsApi.list({}));
  const [showForm, setShowForm] = useState(false);
  const [editing, setEditing] = useState<AcademicSession | null>(null);
  const [form, setForm] = useState<Partial<AcademicSession>>({});

  const deleteMutation = useMutation({
    mutationFn: (id: number) => sessionsApi.delete(id),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['sessions'] }),
  });

  return (
    <CrudSection
      title="Academic Sessions"
      rows={data ?? []}
      isLoading={isLoading}
      columns={['name', 'code', 'start_date', 'end_date', 'is_current', 'term_count']}
      onAdd={() => { setEditing(null); setForm({}); setShowForm(true); }}
      onEdit={(s) => { setEditing(s); setForm(s); setShowForm(true); }}
      onDelete={(id) => { if (confirm('Delete?')) deleteMutation.mutate(id); }}
    >
      <Modal open={showForm} onClose={() => setShowForm(false)} title={editing ? 'Edit Session' : 'New Session'}>
        <FormGrid onSubmit={() => {
          const payload = { ...form, institution: form.institution ?? 1 };
          if (editing) sessionsApi.update(editing.id, payload);
          else sessionsApi.create(payload);
        }} onSuccess={() => { queryClient.invalidateQueries({ queryKey: ['sessions'] }); setShowForm(false); }}>
          <Field label="Name *">
            <input className="input" value={form.name ?? ''} onChange={(e) => setForm({ ...form, name: e.target.value })} />
          </Field>
          <Field label="Code *">
            <input className="input" value={form.code ?? ''} onChange={(e) => setForm({ ...form, code: e.target.value })} />
          </Field>
          <div className="grid grid-cols-2 gap-4">
            <Field label="Start Date">
              <input className="input" type="date" value={form.start_date ?? ''} onChange={(e) => setForm({ ...form, start_date: e.target.value })} />
            </Field>
            <Field label="End Date">
              <input className="input" type="date" value={form.end_date ?? ''} onChange={(e) => setForm({ ...form, end_date: e.target.value })} />
            </Field>
          </div>
        </FormGrid>
      </Modal>
    </CrudSection>
  );
}

// ── Terms ────────────────────────────────────────────────────────

function TermsTab() {
  // Shares the ['terms','all'] cache with the catalogue filter and the
  // Add Offering / Course Copy dialogs, so a term created here shows up
  // in those pickers on their next fetch instead of two shapes fighting
  // over one key.
  const invalidateTerms = useInvalidateTerms();
  const { terms, isLoading } = useTerms();
  const { data: sessions } = useTabData('sessions-ref', () => sessionsApi.list({}));
  const [showForm, setShowForm] = useState(false);
  const [editing, setEditing] = useState<Term | null>(null);
  const [form, setForm] = useState<Partial<Term>>({});

  const deleteMutation = useMutation({
    mutationFn: (id: number) => termsApi.delete(id),
    onSuccess: invalidateTerms,
  });

  return (
    <CrudSection
      title="Terms"
      rows={terms}
      isLoading={isLoading}
      columns={['name', 'code', 'session_name', 'start_date', 'end_date', 'is_registration_open', 'is_active']}
      onAdd={() => { setEditing(null); setForm({}); setShowForm(true); }}
      onEdit={(t) => { setEditing(t); setForm(t); setShowForm(true); }}
      onDelete={(id) => { if (confirm('Delete?')) deleteMutation.mutate(id); }}
    >
      <Modal open={showForm} onClose={() => setShowForm(false)} title={editing ? 'Edit Term' : 'New Term'}>
        <FormGrid onSubmit={() => {
          const payload = { ...form };
          if (editing) termsApi.update(editing.id, payload);
          else termsApi.create(payload);
        }} onSuccess={() => { invalidateTerms(); setShowForm(false); }}>
          <Field label="Name *">
            <input className="input" value={form.name ?? ''} onChange={(e) => setForm({ ...form, name: e.target.value })} />
          </Field>
          <Field label="Code *">
            <input className="input" value={form.code ?? ''} onChange={(e) => setForm({ ...form, code: e.target.value })} />
          </Field>
          <Field label="Session *">
            <select className="input" value={form.session ?? ''} onChange={(e) => setForm({ ...form, session: Number(e.target.value) })}>
              <option value="">— Select —</option>
              {(sessions as any[])?.map((s: any) => (
                <option key={s.id} value={s.id}>{s.name}</option>
              ))}
            </select>
          </Field>
          <div className="grid grid-cols-2 gap-4">
            <Field label="Start Date">
              <input className="input" type="date" value={form.start_date ?? ''} onChange={(e) => setForm({ ...form, start_date: e.target.value })} />
            </Field>
            <Field label="End Date">
              <input className="input" type="date" value={form.end_date ?? ''} onChange={(e) => setForm({ ...form, end_date: e.target.value })} />
            </Field>
          </div>
        </FormGrid>
      </Modal>
    </CrudSection>
  );
}

// ── Shared CRUD Helpers ──────────────────────────────────────────

interface CrudSectionProps {
  title: string;
  rows: Record<string, any>[];
  isLoading: boolean;
  columns: string[];
  onAdd: () => void;
  onEdit: (row: any) => void;
  onDelete: (id: number) => void;
  children: React.ReactNode;
}

function CrudSection({ title, rows: rawRows, isLoading, columns, onAdd, onEdit, onDelete, children }: CrudSectionProps) {
  // Belt and braces against the shared-cache shape mismatch described in
  // useTabData: a paginated object must render as its results, never
  // reach rows.map and take the page to the error boundary.
  const rows = unpackList<Record<string, any>>(rawRows as any);
  return (
    <div>
      <div className="flex items-center justify-between mb-4">
        <h2 className="text-lg font-semibold text-neutral-900">{title} ({rows.length})</h2>
        <button
          onClick={onAdd}
          className="text-sm px-3 py-1.5 bg-primary-600 text-white rounded-md hover:bg-primary-700 transition-colors"
        >
          + Add {title.slice(0, -1)}
        </button>
      </div>

      {isLoading ? (
        <div className="text-neutral-500">Loading...</div>
      ) : rows.length === 0 ? (
        <div className="p-8 text-center text-neutral-500 bg-white rounded-lg border border-neutral-200">
          No records yet.
        </div>
      ) : (
        <div className="bg-white rounded-lg border border-neutral-200 overflow-hidden">
          <table className="w-full">
            <thead className="bg-neutral-50 border-b border-neutral-200">
              <tr>
                {columns.map((col) => (
                  <th key={col} className="text-left px-4 py-3 text-xs font-medium text-neutral-500 uppercase">
                    {col.replace(/_/g, ' ')}
                  </th>
                ))}
                <th className="text-right px-4 py-3 text-xs font-medium text-neutral-500 uppercase">Actions</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-neutral-100">
              {rows.map((row) => (
                <tr key={row.id} className="hover:bg-neutral-50 transition-colors">
                  {columns.map((col) => (
                    <td key={col} className="px-4 py-3 text-sm text-neutral-700">
                      {typeof row[col] === 'boolean'
                        ? (row[col] ? '✅' : '—')
                        : row[col] ?? '—'}
                    </td>
                  ))}
                  <td className="px-4 py-3 text-sm text-right">
                    <button onClick={() => onEdit(row)} className="text-xs text-primary-600 hover:text-primary-700 font-medium mr-2">
                      Edit
                    </button>
                    <button onClick={() => onDelete(row.id)} className="text-xs text-red-500 hover:text-red-700 font-medium">
                      Delete
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {children}
    </div>
  );
}

function Field({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <label className="block">
      <span className="text-sm font-medium text-neutral-700">{label}</span>
      <div className="mt-1">{children}</div>
    </label>
  );
}

function FormGrid({
  children,
  onSubmit,
  onSuccess,
}: {
  children: React.ReactNode;
  onSubmit: () => void;
  onSuccess: () => void;
}) {
  const [pending, setPending] = useState(false);
  const [error, setError] = useState('');

  const handleSubmit = async () => {
    setPending(true);
    setError('');
    try {
      await onSubmit();
      onSuccess();
    } catch (err: any) {
      setError(err?.response?.data?.detail || 'Failed to save.');
    } finally {
      setPending(false);
    }
  };

  return (
    <div className="space-y-4">
      {children}
      {error && <div className="p-3 text-sm rounded-md bg-red-50 border border-red-200 text-red-700">{error}</div>}
      <div className="flex items-center justify-end gap-3 pt-4 border-t border-neutral-200">
        <button onClick={onSuccess} className="px-4 py-2 text-sm font-medium text-neutral-600 hover:bg-neutral-100 rounded-md transition-colors">
          Cancel
        </button>
        <button
          onClick={handleSubmit}
          disabled={pending}
          className="px-4 py-2 text-sm font-medium text-white bg-primary-600 hover:bg-primary-700 rounded-md transition-colors disabled:opacity-50 disabled:cursor-not-allowed"
        >
          {pending ? 'Saving...' : 'Save'}
        </button>
      </div>
    </div>
  );
}
