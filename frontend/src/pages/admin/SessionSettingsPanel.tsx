/**
 * SessionSettingsPanel — ADMIN-TAB-UI-SPEC §3.5 Session Settings.
 *
 * Renders the REAL session policy from Django settings (session cookie age,
 * strict-mode flag). Editable persistence requires a settings store, so the
 * panel is read-only until that lands — §4.1: omit, do not fake.
 */
import { useQuery } from '@tanstack/react-query';
import apiClient from '@/api/client';

interface SessionPolicy {
  timeout_minutes: number;
  concurrent_session_policy: 'single' | 'multiple';
  secure_cookie: boolean;
  source: string;
}

export function SessionSettingsPanel() {
  const { data, isLoading, isError } = useQuery({
    queryKey: ['admin-session-policy'],
    queryFn: async () => {
      const res = await apiClient.get<SessionPolicy>('/admin/session-policy/');
      return res.data;
    },
  });

  if (isLoading) return <p className="text-sm text-neutral-500">Loading session settings…</p>;

  if (isError || !data) {
    return (
      <p className="text-sm text-red-700 bg-red-50 border border-red-200 rounded-md px-3 py-2 max-w-xl" role="alert">
        Session settings could not be loaded.
      </p>
    );
  }

  return (
    <div className="max-w-xl">
      <section className="bg-white border border-neutral-200 rounded-lg p-4">
        <h3 className="text-sm font-semibold text-neutral-900 mb-1">Session policy</h3>
        <p className="text-xs text-neutral-500 mb-3">
          Deployed server configuration (source: {data.source}). Changing these values requires a settings change and restart.
        </p>
        <dl className="space-y-3">
          <div className="flex items-center justify-between border border-neutral-100 rounded-md px-3 py-2">
            <dt className="text-sm text-neutral-700">Idle timeout</dt>
            <dd className="text-sm font-semibold text-neutral-900">
              {data.timeout_minutes > 0 ? `${(data.timeout_minutes / 60).toFixed(0)} h (${data.timeout_minutes} min)` : 'Session-length'}
            </dd>
          </div>
          <div className="flex items-center justify-between border border-neutral-100 rounded-md px-3 py-2">
            <dt className="text-sm text-neutral-700">Concurrent sessions</dt>
            <dd className="text-sm font-semibold text-neutral-900 capitalize">{data.concurrent_session_policy}</dd>
          </div>
          <div className="flex items-center justify-between border border-neutral-100 rounded-md px-3 py-2">
            <dt className="text-sm text-neutral-700">Secure cookie</dt>
            <dd className="text-sm font-semibold text-neutral-900">{data.secure_cookie ? 'Yes' : 'No (development)'}</dd>
          </div>
        </dl>
      </section>
    </div>
  );
}
