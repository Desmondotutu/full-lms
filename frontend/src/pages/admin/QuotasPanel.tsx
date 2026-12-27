/**
 * QuotasPanel — configurable upload / course-storage quotas (P3 H10).
 *
 * Backed by GET/PATCH /api/admin/quotas/ and GET /api/admin/quotas/courses/
 * (usage per course). Enforcement is application-level on every course
 * upload path; the deploy-time proxy/Django body-size limits still apply
 * underneath, which the panel calls out.
 */
import { useEffect, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import apiClient from '@/api/client';

interface Quotas {
  max_upload_file_size_mb: number;
  per_course_storage_quota_mb: number;
}

interface CourseUsage {
  id: number;
  code: string;
  title: string;
  used_bytes: number;
  used_mb: number;
  quota_mb: number;
  remaining_bytes: number | null;
  over_quota: boolean;
}

function formatMb(mb: number): string {
  return mb >= 1024 ? `${(mb / 1024).toFixed(2)} GB` : `${mb.toFixed(2)} MB`;
}

export function QuotasPanel() {
  const queryClient = useQueryClient();
  const [maxUploadMb, setMaxUploadMb] = useState('');
  const [courseQuotaMb, setCourseQuotaMb] = useState('');
  const [search, setSearch] = useState('');
  const [error, setError] = useState('');
  const [saved, setSaved] = useState(false);

  const { data: quotas, isLoading, isError: quotasError, refetch: refetchQuotas } = useQuery({
    queryKey: ['admin-quotas'],
    queryFn: async () => (await apiClient.get<Quotas>('/admin/quotas/')).data,
  });

  const { data: usage, isLoading: usageLoading, isError: usageError, refetch: refetchUsage } = useQuery({
    queryKey: ['admin-course-quotas', search],
    queryFn: async () => {
      const res = await apiClient.get<{ courses: CourseUsage[]; truncated: boolean }>(
        '/admin/quotas/courses/',
        { params: search ? { search } : {} },
      );
      return res.data;
    },
  });

  useEffect(() => {
    if (!quotas) return;
    setMaxUploadMb(String(quotas.max_upload_file_size_mb));
    setCourseQuotaMb(String(quotas.per_course_storage_quota_mb));
  }, [quotas]);

  const mutation = useMutation({
    mutationFn: async () => {
      const res = await apiClient.patch<Quotas>('/admin/quotas/', {
        max_upload_file_size_mb: Number(maxUploadMb),
        per_course_storage_quota_mb: Number(courseQuotaMb),
      });
      return res.data;
    },
    onSuccess: () => {
      setError(''); setSaved(true);
      queryClient.invalidateQueries({ queryKey: ['admin-quotas'] });
      queryClient.invalidateQueries({ queryKey: ['admin-course-quotas'] });
      setTimeout(() => setSaved(false), 3000);
    },
    onError: (err: any) => {
      const payload = err?.response?.data;
      const first = payload && typeof payload === 'object'
        ? Object.values(payload).flat()[0] : null;
      setError(typeof first === 'string'
        ? first
        : 'Quotas could not be saved. Check the values and try again.');
    },
  });

  if (isLoading) {
    return <p className="text-sm text-neutral-500">Loading quotas…</p>;
  }
  if (quotasError) {
    return (
      <div className="text-sm text-red-700">
        Quotas could not be loaded.{' '}
        <button type="button" className="underline" onClick={() => refetchQuotas()}>
          Retry
        </button>
      </div>
    );
  }

  const maxUpload = Number(maxUploadMb);
  const courseQuota = Number(courseQuotaMb);
  const invalid =
    !Number.isInteger(maxUpload) || maxUpload < 1 || maxUpload > 10240 ||
    !Number.isInteger(courseQuota) || courseQuota < 0;

  return (
    <div className="max-w-3xl">
      <p className="text-sm text-neutral-500 mb-4">
        Upload limits enforced on course file uploads, assignment files,
        folder files, content collection, SCORM packages and course images.
        Note: a reverse-proxy body-size limit (e.g. nginx
        client_max_body_size) below these values will still reject larger
        uploads at deploy level — raise it alongside the quota.
      </p>
      {error && (
        <p className="mb-3 text-sm text-red-700 bg-red-50 border border-red-200 rounded-md px-3 py-2" role="alert">{error}</p>
      )}
      {saved && (
        <p className="mb-3 text-sm text-green-700 bg-green-50 border border-green-200 rounded-md px-3 py-2" role="status">Quotas saved.</p>
      )}

      <div className="grid grid-cols-1 md:grid-cols-2 gap-4 mb-4">
        <div>
          <label className="block text-sm font-medium text-neutral-700 mb-1" htmlFor="quota-max-upload">
            Maximum upload file size (MB)
          </label>
          <input id="quota-max-upload" type="number" min={1} max={10240}
            className="input" value={maxUploadMb}
            onChange={(e) => setMaxUploadMb(e.target.value)} />
          <p className="text-xs text-neutral-500 mt-1">
            Default 256 MB. Blackboard parity is 2560 MB.
          </p>
        </div>
        <div>
          <label className="block text-sm font-medium text-neutral-700 mb-1" htmlFor="quota-course">
            Per-course storage quota (MB)
          </label>
          <input id="quota-course" type="number" min={0}
            className="input" value={courseQuotaMb}
            onChange={(e) => setCourseQuotaMb(e.target.value)} />
          <p className="text-xs text-neutral-500 mt-1">
            0 = unlimited. Uploads that would exceed a course's quota are
            rejected with a clear error.
          </p>
        </div>
      </div>

      <button type="button" disabled={mutation.isPending || invalid}
        onClick={() => mutation.mutate()}
        className="px-4 py-2 bg-primary-600 text-white rounded-md text-sm font-medium hover:bg-primary-700 disabled:opacity-50 mb-8">
        {mutation.isPending ? 'Saving…' : 'Save quotas'}
      </button>

      <h3 className="text-sm font-semibold text-neutral-900 mb-2">Course storage usage</h3>
      <input type="search" className="input max-w-sm mb-3" value={search}
        onChange={(e) => setSearch(e.target.value)}
        placeholder="Search by course code or title…"
        aria-label="Search courses" />
      <div className="bg-white border border-neutral-200 rounded-lg overflow-hidden">
        <table className="w-full text-sm">
          <thead>
            <tr className="bg-neutral-50 text-left text-xs uppercase tracking-wider text-neutral-500">
              <th className="px-4 py-2 font-medium">Course</th>
              <th className="px-4 py-2 font-medium">Used</th>
              <th className="px-4 py-2 font-medium">Quota</th>
              <th className="px-4 py-2 font-medium">Status</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-neutral-100">
            {(usage?.courses ?? []).map((c) => (
              <tr key={c.id}>
                <td className="px-4 py-2">
                  <span className="font-medium text-neutral-800">{c.code}</span>
                  <span className="block text-xs text-neutral-500">{c.title}</span>
                </td>
                <td className="px-4 py-2 text-neutral-700">{formatMb(c.used_mb)}</td>
                <td className="px-4 py-2 text-neutral-700">
                  {c.quota_mb ? formatMb(c.quota_mb) : 'Unlimited'}
                </td>
                <td className="px-4 py-2">
                  {c.over_quota ? (
                    <span className="text-xs px-2 py-1 rounded-full bg-red-50 text-red-700">Over quota</span>
                  ) : (
                    <span className="text-xs px-2 py-1 rounded-full bg-green-50 text-green-700">Within quota</span>
                  )}
                </td>
              </tr>
            ))}
            {usageLoading && (
              <tr>
                <td colSpan={4} className="px-4 py-4 text-center text-neutral-500">
                  Loading course usage…
                </td>
              </tr>
            )}
            {usageError && !usageLoading && (
              <tr>
                <td colSpan={4} className="px-4 py-4 text-center text-red-700">
                  Course usage could not be loaded.{' '}
                  <button type="button" className="underline" onClick={() => refetchUsage()}>
                    Retry
                  </button>
                </td>
              </tr>
            )}
            {!usageLoading && !usageError && (usage?.courses ?? []).length === 0 && (
              <tr>
                <td colSpan={4} className="px-4 py-4 text-center text-neutral-500">
                  No courses found.
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </div>
      {usage?.truncated && (
        <p className="text-xs text-neutral-500 mt-2">
          Showing the first 100 courses — search to narrow the list.
        </p>
      )}
    </div>
  );
}
