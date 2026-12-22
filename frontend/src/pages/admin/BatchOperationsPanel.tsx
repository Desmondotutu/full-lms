/**
 * BatchOperationsPanel — batch course creation, batch user deletion and
 * batch enrolment entry points (P3 H5).
 *
 * - Courses: POST /api/bulk-import/courses/ (CSV, idempotent on code).
 * - Users: POST /api/admin/users/batch-delete/ (deactivate by default;
 *   permanent only for platform admins; safeguards enforced server-side).
 * - Enrolment: the existing Bulk Import page (/bulk-import, CSV students
 *   into an offering) — linked, not duplicated.
 */
import { useState } from 'react';
import { Link } from 'react-router-dom';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import apiClient from '@/api/client';
import { unpackList } from '@/api/pagination';

interface CourseImportResult {
  total_rows: number;
  created_count: number;
  updated_count: number;
  error_count: number;
  errors: Array<{ row: number; code: string; errors: string[] }>;
  format: string;
}

interface AdminUserRow {
  id: number;
  email: string;
  first_name: string;
  last_name: string;
  role: string;
  is_active: boolean;
  is_superuser: boolean;
}

interface BatchDeleteResult {
  deleted_count: number;
  deactivated_count: number;
  error_count: number;
  errors: Array<{ id: number; email?: string; errors: string[] }>;
}

const COURSE_CSV_FORMAT =
  'code,title,programme,department,term,section,credits,level,description,instructor_email,capacity,status,institution';

function errorMessage(err: any, fallback: string): string {
  const payload = err?.response?.data;
  if (payload && typeof payload === 'object') {
    const first = Object.values(payload).flat()[0];
    if (typeof first === 'string') return first;
    if (typeof payload.detail === 'string') return payload.detail;
  }
  return fallback;
}

export function BatchOperationsPanel() {
  const [tab, setTab] = useState<'courses' | 'users' | 'enrolment'>('courses');
  return (
    <div className="max-w-3xl">
      <div className="flex gap-0 border-b border-neutral-200 mb-6" role="tablist" aria-label="Batch operations">
        {([
          ['courses', 'Batch course creation'],
          ['users', 'Batch user deletion'],
          ['enrolment', 'Batch enrolment'],
        ] as const).map(([key, label]) => (
          <button key={key} role="tab" aria-selected={tab === key}
            onClick={() => setTab(key)}
            className={`px-4 py-2 text-sm font-medium border-b-2 -mb-px ${
              tab === key
                ? 'border-primary-600 text-primary-700'
                : 'border-transparent text-neutral-500 hover:text-neutral-700'
            }`}>
            {label}
          </button>
        ))}
      </div>
      {tab === 'courses' && <BatchCourses />}
      {tab === 'users' && <BatchUserDeletion />}
      {tab === 'enrolment' && (
        <div>
          <p className="text-sm text-neutral-500 mb-4">
            Batch enrolment imports a CSV of students into a course offering,
            creating accounts where needed. It lives on the Bulk Import page.
          </p>
          <Link to="/bulk-import"
            className="inline-block px-4 py-2 bg-primary-600 text-white rounded-md text-sm font-medium hover:bg-primary-700">
            Open Bulk Import (enrolment)
          </Link>
        </div>
      )}
    </div>
  );
}

function BatchCourses() {
  const [file, setFile] = useState<File | null>(null);
  const [result, setResult] = useState<CourseImportResult | null>(null);
  const [error, setError] = useState('');

  const mutation = useMutation({
    mutationFn: async () => {
      const form = new FormData();
      form.append('file', file!);
      const res = await apiClient.post<CourseImportResult>(
        '/bulk-import/courses/', form,
        { headers: { 'Content-Type': 'multipart/form-data' } },
      );
      return res.data;
    },
    onSuccess: (data) => { setResult(data); setError(''); },
    onError: (err: any) => setError(errorMessage(err, 'Course import failed. Check the CSV format.')),
  });

  return (
    <div>
      <p className="text-sm text-neutral-500 mb-3">
        Upload a CSV to create courses in bulk. Only <code>code</code> and{' '}
        <code>title</code> are required; re-running the same file updates the
        existing courses (idempotent on code) instead of duplicating them. A{' '}
        <code>term</code> column also creates/updates the course offering.
      </p>
      <details className="text-xs text-neutral-500 mb-4">
        <summary className="cursor-pointer font-medium text-neutral-700">CSV format</summary>
        <code className="block mt-2 bg-neutral-50 border border-neutral-200 rounded-md px-3 py-2 overflow-x-auto whitespace-nowrap">
          {COURSE_CSV_FORMAT}
        </code>
        <p className="mt-2">
          programme (aliases: program, category) and department match by code
          or name; term matches by code or name; level is one of remedial,
          undergraduate, graduate, doctoral, professional; status is draft,
          open, closed, complete or cancelled.
        </p>
      </details>
      {error && (
        <p className="mb-3 text-sm text-red-700 bg-red-50 border border-red-200 rounded-md px-3 py-2" role="alert">{error}</p>
      )}
      <div className="flex items-center gap-3 mb-4">
        <input type="file" accept=".csv" aria-label="Course CSV file"
          onChange={(e) => setFile(e.target.files?.[0] ?? null)}
          className="text-sm text-neutral-700" />
        <button type="button" disabled={!file || mutation.isPending}
          onClick={() => mutation.mutate()}
          className="px-4 py-2 bg-primary-600 text-white rounded-md text-sm font-medium hover:bg-primary-700 disabled:opacity-50">
          {mutation.isPending ? 'Importing…' : 'Import courses'}
        </button>
      </div>
      {result && (
        <div className="text-sm">
          <p className="mb-2 text-neutral-700">
            {result.total_rows} rows: {result.created_count} created,{' '}
            {result.updated_count} updated, {result.error_count} errors.
          </p>
          {result.errors.length > 0 && (
            <ul className="bg-red-50 border border-red-200 rounded-md px-3 py-2 text-red-700 space-y-1">
              {result.errors.map((e) => (
                <li key={e.row}>Row {e.row}{e.code ? ` (${e.code})` : ''}: {e.errors.join('; ')}</li>
              ))}
            </ul>
          )}
        </div>
      )}
    </div>
  );
}

function BatchUserDeletion() {
  const queryClient = useQueryClient();
  const [search, setSearch] = useState('');
  const [selected, setSelected] = useState<Set<number>>(new Set());
  const [permanent, setPermanent] = useState(false);
  const [confirmText, setConfirmText] = useState('');
  const [result, setResult] = useState<BatchDeleteResult | null>(null);
  const [error, setError] = useState('');

  const { data } = useQuery({
    queryKey: ['batch-delete-users', search],
    queryFn: async () => {
      const res = await apiClient.get('/admin/users/', {
        params: search ? { search } : {},
      });
      return unpackList<AdminUserRow>(res.data);
    },
  });
  const users = data ?? [];

  const mutation = useMutation({
    mutationFn: async () => {
      const res = await apiClient.post<BatchDeleteResult>(
        '/admin/users/batch-delete/',
        { user_ids: [...selected], confirm: true, permanent },
      );
      return res.data;
    },
    onSuccess: (data) => {
      setResult(data); setError(''); setSelected(new Set()); setConfirmText('');
      queryClient.invalidateQueries({ queryKey: ['batch-delete-users'] });
    },
    onError: (err: any) => setError(errorMessage(err, 'Batch deletion failed.')),
  });

  const toggle = (id: number) => {
    setSelected((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id); else next.add(id);
      return next;
    });
  };

  return (
    <div>
      <p className="text-sm text-neutral-500 mb-3">
        Select users to deactivate in bulk (the default, reversible). Permanent
        deletion is restricted to platform admins. Safeguards: you cannot
        delete yourself, superadmin accounts cannot be batch-deleted, and the
        last active administrator cannot be removed.
      </p>
      {error && (
        <p className="mb-3 text-sm text-red-700 bg-red-50 border border-red-200 rounded-md px-3 py-2" role="alert">{error}</p>
      )}
      <input type="search" className="input max-w-sm mb-3" value={search}
        onChange={(e) => setSearch(e.target.value)}
        placeholder="Search users by name, email or staff ID…"
        aria-label="Search users" />
      <div className="bg-white border border-neutral-200 rounded-lg overflow-hidden mb-4">
        <table className="w-full text-sm">
          <thead>
            <tr className="bg-neutral-50 text-left text-xs uppercase tracking-wider text-neutral-500">
              <th className="px-4 py-2 font-medium">Select</th>
              <th className="px-4 py-2 font-medium">User</th>
              <th className="px-4 py-2 font-medium">Role</th>
              <th className="px-4 py-2 font-medium">Status</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-neutral-100">
            {users.map((u) => (
              <tr key={u.id}>
                <td className="px-4 py-2">
                  <input type="checkbox" checked={selected.has(u.id)}
                    onChange={() => toggle(u.id)}
                    aria-label={`Select ${u.email}`}
                    className="rounded border-neutral-300" />
                </td>
                <td className="px-4 py-2">
                  <span className="font-medium text-neutral-800">
                    {`${u.first_name} ${u.last_name}`.trim() || u.email}
                  </span>
                  <span className="block text-xs text-neutral-500">{u.email}</span>
                </td>
                <td className="px-4 py-2 text-neutral-700">{u.role.replace(/_/g, ' ')}</td>
                <td className="px-4 py-2 text-neutral-700">
                  {u.is_superuser ? 'Superadmin' : u.is_active ? 'Active' : 'Inactive'}
                </td>
              </tr>
            ))}
            {users.length === 0 && (
              <tr>
                <td colSpan={4} className="px-4 py-4 text-center text-neutral-500">No users found.</td>
              </tr>
            )}
          </tbody>
        </table>
      </div>

      <label className="flex items-center gap-2 mb-3 text-sm text-neutral-700">
        <input type="checkbox" checked={permanent}
          onChange={(e) => setPermanent(e.target.checked)}
          className="rounded border-neutral-300" />
        Permanently delete (platform admins only; otherwise accounts are deactivated)
      </label>
      <label className="block text-sm font-medium text-neutral-700 mb-1" htmlFor="batch-delete-confirm">
        Type DELETE to confirm ({selected.size} selected)
      </label>
      <div className="flex items-center gap-3">
        <input id="batch-delete-confirm" className="input w-40" value={confirmText}
          onChange={(e) => setConfirmText(e.target.value)} placeholder="DELETE" />
        <button type="button"
          disabled={selected.size === 0 || confirmText !== 'DELETE' || mutation.isPending}
          onClick={() => mutation.mutate()}
          className="px-4 py-2 bg-red-600 text-white rounded-md text-sm font-medium hover:bg-red-700 disabled:opacity-50">
          {mutation.isPending
            ? 'Working…'
            : permanent ? 'Permanently delete selected' : 'Deactivate selected'}
        </button>
      </div>

      {result && (
        <div className="text-sm mt-4">
          <p className="mb-2 text-neutral-700">
            {result.deactivated_count} deactivated, {result.deleted_count} permanently
            deleted, {result.error_count} errors.
          </p>
          {result.errors.length > 0 && (
            <ul className="bg-red-50 border border-red-200 rounded-md px-3 py-2 text-red-700 space-y-1">
              {result.errors.map((e, i) => (
                <li key={`${e.id}-${i}`}>
                  {e.email || `User ${e.id}`}: {e.errors.join('; ')}
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
    </div>
  );
}
