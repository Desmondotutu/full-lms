import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import { useRef, useState } from 'react';
import { scormPackagesApi, type ScormPackage } from '@/api/phaseE';
import { scormRuntimeApi, type ScormRollupRow } from '@/api/phaseF';
import { unpackList } from '@/api/pagination';

/**
 * SCORM package manager + rollup analytics (gap-analysis row #18).
 * Uploads a zip; the backend parses imsmanifest.xml for version,
 * identifier and launch file. Staff-only.
 */
export function ScormManager({
  courseId,
  offeringId,
}: {
  courseId: number;
  offeringId?: number;
}) {
  const queryClient = useQueryClient();
  const fileInputRef = useRef<HTMLInputElement>(null);
  const [title, setTitle] = useState('');
  const [error, setError] = useState<string | null>(null);

  const { data: packagesResp, isLoading } = useQuery({
    queryKey: ['scorm-packages', courseId],
    queryFn: async () => {
      const res = await scormPackagesApi.list({ course: String(courseId) });
      return res.data;
    },
  });
  const packages = unpackList(packagesResp) as ScormPackage[];

  const { data: rollupResp } = useQuery({
    queryKey: ['scorm-rollup', offeringId],
    queryFn: async () => {
      const res = await scormRuntimeApi.offeringRollup(offeringId!);
      return res.data;
    },
    enabled: !!offeringId,
  });

  const upload = useMutation({
    mutationFn: (file: File) => {
      const form = new FormData();
      form.append('course', String(courseId));
      form.append('title', title || file.name.replace(/\.zip$/i, ''));
      form.append('package_file', file);
      return scormPackagesApi.create(form);
    },
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['scorm-packages', courseId] });
      setTitle('');
      setError(null);
      if (fileInputRef.current) fileInputRef.current.value = '';
    },
    onError: (err: unknown) => {
      const detail =
        (err as { response?: { data?: { package_file?: string[]; detail?: string } } })
          ?.response?.data;
      setError(
        detail?.package_file?.[0] ??
          detail?.detail ??
          'Import failed — is this a valid SCORM zip?',
      );
    },
    meta: { toast: { success: 'SCORM package imported.' } },
  });

  const remove = useMutation({
    mutationFn: scormPackagesApi.remove,
    onSuccess: () =>
      queryClient.invalidateQueries({ queryKey: ['scorm-packages', courseId] }),
    meta: { toast: { success: 'SCORM package deleted.' } },
  });

  const rollupFor = (pkg: ScormPackage): ScormRollupRow | undefined =>
    rollupResp?.packages.find((p) => p.package_id === pkg.id);

  const inputCls =
    'w-full border border-neutral-300 rounded-md px-2 py-1.5 text-sm focus:outline-none focus:ring-1 focus:ring-primary-500';

  return (
    <div className="border border-neutral-200 rounded-lg bg-white">
      <div className="px-4 py-3 border-b border-neutral-100">
        <h3 className="text-sm font-semibold text-neutral-900">SCORM packages</h3>
        <p className="text-xs text-neutral-500">
          Import SCORM 1.2 / 2004 zips; manifest metadata is parsed automatically.
          Each package gets a gradebook column (max 100, weight 0 until you
          set one) and each learner&apos;s best-attempt score syncs into it.
        </p>
      </div>

      <div className="px-4 py-3 space-y-3">
        <div className="flex flex-col sm:flex-row gap-2">
          <input
            value={title}
            onChange={(e) => setTitle(e.target.value)}
            placeholder="Package title (optional)"
            className={inputCls}
          />
          <input
            ref={fileInputRef}
            type="file"
            accept=".zip,application/zip"
            onChange={(e) => {
              const file = e.target.files?.[0];
              setError(null);
              if (file) upload.mutate(file);
            }}
            className="text-sm text-neutral-600 file:mr-2 file:px-3 file:py-1.5 file:rounded-md file:border-0 file:bg-primary-600 file:text-white file:text-sm file:hover:bg-primary-700"
          />
        </div>
        {upload.isPending && (
          <p className="text-xs text-neutral-500" role="status">
            Importing and parsing manifest…
          </p>
        )}
        {error && (
          <p className="text-xs text-red-600" role="alert">
            {error}
          </p>
        )}

        {isLoading ? (
          <p className="text-xs text-neutral-500">Loading packages…</p>
        ) : packages.length === 0 ? (
          <p className="text-xs text-neutral-500">No SCORM packages imported.</p>
        ) : (
          <ul className="space-y-2" aria-label="SCORM packages">
            {packages.map((pkg) => {
              const rollup = rollupFor(pkg);
              return (
                <li
                  key={pkg.id}
                  className="border border-neutral-200 rounded-md px-3 py-2"
                >
                  <div className="flex items-start justify-between gap-3">
                    <div>
                      <p className="text-sm font-medium text-neutral-800">
                        {pkg.title}{' '}
                        <span className="text-xs text-neutral-400">
                          (SCORM {pkg.version})
                        </span>
                      </p>
                      <p className="text-xs text-neutral-500">
                        launch: {pkg.launch_file || '—'}
                      </p>
                    </div>
                    <button
                      onClick={() => remove.mutate(pkg.id)}
                      className="text-xs text-red-500 hover:text-red-700"
                      aria-label={`Delete ${pkg.title}`}
                    >
                      Delete
                    </button>
                  </div>
                  {rollup && (
                    <p className="text-xs text-neutral-500 mt-1">
                      {rollup.attempted}/{rollup.enrolled} attempted ·{' '}
                      {rollup.completed} completed · {rollup.passed} passed
                      {rollup.avg_score !== null
                        ? ` · avg ${rollup.avg_score}%`
                        : ''}
                    </p>
                  )}
                </li>
              );
            })}
          </ul>
        )}
      </div>
    </div>
  );
}
