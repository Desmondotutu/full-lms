import { useState, useRef } from 'react';
import { useQuery } from '@tanstack/react-query';
import { offeringsApi } from '@/api/courses';
import apiClient from '@/api/client';
import { useRoles } from '@/hooks/useRoles';
import { unpackList } from '@/api/pagination';
import type { CourseOffering } from '@/types/models';

interface ImportResult {
  total_rows: number;
  success_count: number;
  error_count: number;
  errors: Array<{ row: number; email: string; error: string }>;
  created_user_ids: number[];
  created_enrollment_ids: number[];
}

export function BulkImport() {
  const { hasAnyRole } = useRoles();
  // POST /bulk-import/students/ needs TENANT_MANAGE_USERS
  // (core_platform.rbac): institution_admin, user_admin and platform_admin
  // (the super role) — the same set ROUTE_ROLES['/bulk-import'] admits.
  // Union Rule via useRoles — any held role qualifies.
  const canImport = hasAnyRole(['institution_admin', 'user_admin', 'platform_admin']);

  const [offeringId, setOfferingId] = useState('');
  const [file, setFile] = useState<File | null>(null);
  const [importing, setImporting] = useState(false);
  const [result, setResult] = useState<ImportResult | null>(null);
  const [error, setError] = useState('');
  const fileInputRef = useRef<HTMLInputElement>(null);

  const { data: offeringsResp } = useQuery({
    queryKey: ['offerings'],
    // Cache the unpacked array, matching Announcements, the other
    // ['offerings'] consumer that renders data directly. Caching the raw
    // paginated response here meant whichever page fetched first decided
    // the shape for both, and the loser crashed on `.map is not a
    // function` when switching pages quickly. The render-time unpackList
    // below still tolerates a raw response cached by Enrollments'
    // EnrollForm, which stores res.data under the same key.
    queryFn: async () => { const res = await offeringsApi.list(); return unpackList<CourseOffering>(res.data); },
    staleTime: 60_000,
  });
  const offerings = unpackList<CourseOffering>(offeringsResp as any);

  if (!canImport) {
    return (
      <div className="p-12 text-center text-neutral-500">
        You need administrator access to perform bulk imports.
      </div>
    );
  }

  const handleImport = async () => {
    if (!file || !offeringId) return;
    setImporting(true);
    setError('');
    setResult(null);

    const formData = new FormData();
    formData.append('file', file);
    formData.append('offering_id', offeringId);

    try {
      const res = await apiClient.post<ImportResult>('/bulk-import/students/', formData, {
        headers: { 'Content-Type': 'multipart/form-data' },
      });
      setResult(res.data);
    } catch (err: any) {
      setError(err?.response?.data?.detail || 'Import failed. Check your CSV format.');
    } finally {
      setImporting(false);
    }
  };

  return (
    <div className="max-w-2xl">
      <div className="mb-6">
        <h1 className="text-2xl font-bold text-neutral-900">Bulk Import Students</h1>
        <p className="text-sm text-neutral-500 mt-1">
          Upload a CSV file to create or update students and enroll them in a course offering.
        </p>
      </div>

      <div className="bg-white border border-neutral-200 rounded-lg p-6 mb-6">
        <div className="space-y-4">
          {/* Offering selector */}
          <label className="block">
            <span className="text-sm font-medium text-neutral-700">Target Offering *</span>
            <select
              className="input mt-1"
              value={offeringId}
              onChange={(e) => setOfferingId(e.target.value)}
            >
              <option value="">— Select offering —</option>
              {offerings?.map((off) => (
                <option key={off.id} value={off.id}>
                  {off.course_code} — Section {off.section} ({off.term_name})
                </option>
              ))}
            </select>
          </label>

          {/* File input */}
          <div>
            <span className="text-sm font-medium text-neutral-700">CSV File *</span>
            <div className="mt-1">
              <input
                ref={fileInputRef}
                type="file"
                accept=".csv"
                onChange={(e) => setFile(e.target.files?.[0] ?? null)}
                className="block w-full text-sm text-neutral-700
                  file:mr-4 file:py-2 file:px-4
                  file:rounded-md file:border-0
                  file:text-sm file:font-medium
                  file:bg-primary-50 file:text-primary-700
                  hover:file:bg-primary-100
                  file:cursor-pointer file:transition-colors
                  cursor-pointer"
              />
            </div>
            {file && (
              <p className="text-xs text-neutral-500 mt-1">
                Selected: {file.name} ({(file.size / 1024).toFixed(1)} KB)
              </p>
            )}
          </div>

          {/* Expected format */}
          <details className="text-xs text-neutral-500">
            <summary className="cursor-pointer font-medium">CSV format (click to expand)</summary>
            <pre className="mt-2 bg-neutral-50 p-3 rounded text-xs overflow-x-auto">
              email,first_name,last_name,staff_id{'\n'}
              alice@uni.edu,Alice,Johnson,S12345{'\n'}
              bob@uni.edu,Bob,Smith,S12346{'\n'}
              carol@uni.edu,Carol,Williams,S12347
            </pre>
            <p className="mt-1">Column <code>email</code> is required. All others are optional.</p>
          </details>

          {/* Error */}
          {error && (
            <div className="p-3 text-sm rounded-md bg-red-50 border border-red-200 text-red-700">
              {error}
            </div>
          )}

          {/* Submit */}
          <div className="pt-2">
            <button
              onClick={handleImport}
              disabled={!file || !offeringId || importing}
              className="px-4 py-2 text-sm font-medium text-white bg-primary-600 hover:bg-primary-700 rounded-md transition-colors disabled:opacity-50 disabled:cursor-not-allowed"
            >
              {importing ? (
                <span className="inline-flex items-center gap-2">
                  <svg className="animate-spin h-4 w-4" viewBox="0 0 24 24">
                    <circle className="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" strokeWidth="4" fill="none" />
                    <path className="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4z" />
                  </svg>
                  Importing...
                </span>
              ) : (
                'Upload & Import'
              )}
            </button>
          </div>
        </div>
      </div>

      {/* Results */}
      {result && (
        <div className="bg-white border border-neutral-200 rounded-lg p-6">
          <h2 className="text-lg font-semibold text-neutral-900 mb-4">Import Results</h2>

          <div className="grid grid-cols-3 gap-4 mb-6">
            <StatCard label="Total Rows" value={result.total_rows} className="bg-neutral-50" />
            <StatCard label="Succeeded" value={result.success_count} className="bg-green-50 text-green-700" />
            <StatCard label="Errors" value={result.error_count} className={result.error_count > 0 ? 'bg-red-50 text-red-700' : 'bg-neutral-50'} />
          </div>

          {result.error_count > 0 && (
            <div className="mb-6">
              <h3 className="text-sm font-semibold text-red-700 mb-2">Errors</h3>
              <div className="space-y-1">
                {result.errors.map((err, i) => (
                  <div key={i} className="text-sm text-red-600 bg-red-50 rounded px-3 py-1.5">
                    <span className="font-medium">Row {err.row}</span>
                    {err.email && <span className="text-neutral-500"> ({err.email})</span>}
                    : {err.error}
                  </div>
                ))}
              </div>
            </div>
          )}

          <div className="text-sm text-neutral-500">
            Created {result.created_user_ids.length} student(s) and {result.created_enrollment_ids.length} enrollment(s).
          </div>

          <button
            onClick={() => setResult(null)}
            className="mt-4 px-4 py-2 text-sm font-medium border border-neutral-300 rounded-md hover:bg-neutral-50 transition-colors"
          >
            Clear Results & Import Another
          </button>
        </div>
      )}
    </div>
  );
}

function StatCard({ label, value, className = '' }: { label: string; value: number; className?: string }) {
  return (
    <div className={`rounded-lg p-4 text-center border border-neutral-200 ${className}`}>
      <div className="text-2xl font-bold">{value}</div>
      <div className="text-xs mt-1 opacity-70">{label}</div>
    </div>
  );
}
