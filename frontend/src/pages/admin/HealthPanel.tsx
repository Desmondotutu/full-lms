/**
 * HealthPanel — ADMIN-TAB-UI-SPEC §3.10 System: Version / Health & Status.
 *
 * Reads the real observability endpoint (/health/ — database, redis, storage,
 * celery) and the SPA build version. Read-only; no settings are faked.
 */
import { useQuery } from '@tanstack/react-query';

interface ComponentHealth {
  status: string;
  [key: string]: unknown;
}

interface HealthResponse {
  status: string;
  components?: Record<string, ComponentHealth>;
}

const COMPONENT_LABELS: Record<string, string> = {
  database: 'Database',
  redis: 'Redis / Cache',
  storage: 'File Storage',
  celery: 'Background Workers',
};

const STATUS_STYLES: Record<string, string> = {
  healthy: 'bg-green-50 text-green-700',
  degraded: 'bg-amber-50 text-amber-700',
  unhealthy: 'bg-red-50 text-red-700',
};

export function HealthPanel() {
  const { data, isLoading, isError, refetch } = useQuery({
    queryKey: ['admin-health'],
    queryFn: async () => {
      const res = await fetch('/health/', { credentials: 'same-origin' });
      if (!res.ok) throw new Error(`Health endpoint returned ${res.status}`);
      return (await res.json()) as HealthResponse;
    },
    refetchInterval: 60_000,
  });

  const buildDate = import.meta.env?.VITE_BUILD_DATE as string | undefined;

  if (isLoading) return <p className="text-sm text-neutral-500">Checking services…</p>;

  if (isError) {
    return (
      <div className="max-w-xl">
        <p className="text-sm text-red-700 bg-red-50 border border-red-200 rounded-md px-3 py-2 mb-3" role="alert">
          The health endpoint could not be reached.
        </p>
        <button onClick={() => refetch()} className="btn-secondary text-sm">
          Retry
        </button>
      </div>
    );
  }

  const overall = data?.status ?? 'unknown';
  const components = Object.entries(data?.components ?? {});

  return (
    <div className="max-w-xl">
      <div className="flex items-center gap-3 mb-4">
        <h3 className="text-sm font-semibold text-neutral-900">Overall status</h3>
        <span className={`text-xs px-2 py-1 rounded-full font-semibold ${STATUS_STYLES[overall] ?? 'bg-neutral-100 text-neutral-600'}`}>
          {overall}
        </span>
      </div>

      <dl className="bg-white border border-neutral-200 rounded-lg divide-y divide-neutral-100 mb-6">
        {components.length === 0 && (
          <p className="px-4 py-3 text-sm text-neutral-500">No component detail reported.</p>
        )}
        {components.map(([key, comp]) => (
          <div key={key} className="flex items-center justify-between px-4 py-3">
            <dt className="text-sm text-neutral-700">{COMPONENT_LABELS[key] ?? key}</dt>
            <dd>
              <span className={`text-xs px-2 py-0.5 rounded-full ${STATUS_STYLES[comp?.status] ?? 'bg-neutral-100 text-neutral-600'}`}>
                {comp?.status ?? 'unknown'}
              </span>
            </dd>
          </div>
        ))}
      </dl>

      <div className="bg-white border border-neutral-200 rounded-lg px-4 py-3">
        <h3 className="text-sm font-semibold text-neutral-900 mb-2">Version</h3>
        <p className="text-sm text-neutral-600">
          AviatoLMS — Unified Upgrade Program, Phase 1.
        </p>
        {buildDate && <p className="text-xs text-neutral-400 mt-1">Frontend build: {buildDate}</p>}
        <p className="text-xs text-neutral-400 mt-1">
          Release notes are published with each phase of the upgrade program (docs/lms-upgrade/).
        </p>
      </div>
    </div>
  );
}
