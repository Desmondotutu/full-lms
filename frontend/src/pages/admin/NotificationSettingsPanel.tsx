/**
 * NotificationSettingsPanel — ADMIN-TAB-UI-SPEC §3.4 Notification Settings.
 *
 * Shows the global defaults users receive (stream/email/push), served from
 * the real notification preferences endpoint. Channel defaults are editable
 * in NotificationPreferences (self-service); a global override store does
 * not exist yet, so this page is read-only — §4.1: omit, do not fake.
 */
import { useQuery } from '@tanstack/react-query';
import apiClient from '@/api/client';

interface GlobalDefaults {
  events: Array<{
    event: string;
    label: string;
    in_app: boolean;
    email: boolean;
    digest: boolean;
  }>;
}

export function NotificationSettingsPanel() {
  const { data, isLoading, isError } = useQuery({
    queryKey: ['admin-notification-defaults'],
    queryFn: async () => {
      const res = await apiClient.get<GlobalDefaults>('/admin/notification-defaults/');
      return res.data;
    },
  });

  if (isLoading) return <p className="text-sm text-neutral-500">Loading notification defaults…</p>;

  if (isError || !data) {
    return (
      <p className="text-sm text-red-700 bg-red-50 border border-red-200 rounded-md px-3 py-2 max-w-xl" role="alert">
        Notification defaults could not be loaded.
      </p>
    );
  }

  return (
    <div className="max-w-xl">
      <p className="text-sm text-neutral-500 mb-4">
        Default routing for each notification type (in-app stream, email, daily
        digest). Individuals adjust their own preferences from Profile →
        Notification Settings.
      </p>
      <ul className="bg-white border border-neutral-200 rounded-lg divide-y divide-neutral-100">
        {data.events.map((e) => (
          <li key={e.event} className="px-4 py-3 flex items-center justify-between gap-4">
            <p className="text-sm font-medium text-neutral-900">{e.label}</p>
            <div className="flex items-center gap-2 shrink-0">
              <span className={`text-xs px-2 py-0.5 rounded-full ${e.in_app ? 'bg-green-50 text-green-700' : 'bg-neutral-100 text-neutral-600'}`}>
                In-app {e.in_app ? 'on' : 'off'}
              </span>
              <span className={`text-xs px-2 py-0.5 rounded-full ${e.email ? 'bg-green-50 text-green-700' : 'bg-neutral-100 text-neutral-600'}`}>
                Email {e.email ? 'on' : 'off'}
              </span>
              <span className={`text-xs px-2 py-0.5 rounded-full ${e.digest ? 'bg-green-50 text-green-700' : 'bg-neutral-100 text-neutral-600'}`}>
                Digest {e.digest ? 'on' : 'off'}
              </span>
            </div>
          </li>
        ))}
      </ul>
    </div>
  );
}
