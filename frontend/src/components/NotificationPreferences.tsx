import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import { notificationPrefsApi } from '@/api/phaseF';

const EVENT_LABELS: Record<string, string> = {
  grade_posted: 'Grades posted',
  announcement: 'Announcements',
  enrollment: 'Enrolment updates',
  add_drop: 'Add/drop requests',
  deadline: 'Deadlines & due dates',
  system: 'System notices',
};

/**
 * Per-event notification routing (in-app / email / roll into the daily
 * digest) plus a preview of today's digest. Blackboard "notification
 * settings" parity.
 */
export function NotificationPreferences() {
  const queryClient = useQueryClient();

  const { data: prefs, isLoading } = useQuery({
    queryKey: ['notification-preferences'],
    queryFn: async () => {
      const res = await notificationPrefsApi.list();
      return res.data;
    },
  });

  const { data: digest } = useQuery({
    queryKey: ['notification-digest'],
    queryFn: async () => {
      const res = await notificationPrefsApi.digest();
      return res.data;
    },
  });

  const update = useMutation({
    mutationFn: ({
      event,
      field,
      value,
    }: {
      event: string;
      field: 'in_app' | 'email' | 'digest';
      value: boolean;
    }) => notificationPrefsApi.update(event, { [field]: value }),
    onSuccess: () =>
      queryClient.invalidateQueries({ queryKey: ['notification-preferences'] }),
  });

  if (isLoading || !prefs) {
    return (
      <div className="border border-neutral-200 rounded-lg bg-white p-4">
        <p className="text-sm text-neutral-500">Loading notification settings…</p>
      </div>
    );
  }

  const rows = prefs.filter((p) => EVENT_LABELS[p.event]);
  const checkbox = (
    checked: boolean,
    label: string,
    onChange: () => void,
    disabled = false,
  ) => (
    <label
      key={label}
      className="flex items-center gap-1.5 text-xs text-neutral-600"
      title={disabled ? 'In-app notifications are always on' : undefined}
    >
      <input
        type="checkbox"
        checked={checked}
        disabled={disabled}
        onChange={onChange}
        className="h-3.5 w-3.5 rounded border-neutral-300 text-primary-600 focus:ring-primary-500"
      />
      {label}
    </label>
  );

  return (
    <div className="border border-neutral-200 rounded-lg bg-white">
      <div className="px-4 py-3 border-b border-neutral-100">
        <h3 className="text-sm font-semibold text-neutral-900">
          Notification settings
        </h3>
        <p className="text-xs text-neutral-500">
          Choose how each event reaches you. “Digest” batches events into a
          once-daily summary instead of immediate email.
        </p>
      </div>

      <div className="px-4 py-2">
        <div className="grid grid-cols-[1fr_repeat(3,minmax(0,5rem))] gap-x-2 py-1.5 text-xs font-medium text-neutral-400 border-b border-neutral-100">
          <span>Event</span>
          <span className="text-center">In-app</span>
          <span className="text-center">Email</span>
          <span className="text-center">Digest</span>
        </div>
        {rows.map((pref) => (
          <div
            key={pref.event}
            className="grid grid-cols-[1fr_repeat(3,minmax(0,5rem))] gap-x-2 items-center py-2 border-b border-neutral-50"
          >
            <span className="text-sm text-neutral-700">
              {EVENT_LABELS[pref.event]}
            </span>
            {checkbox(pref.in_app, 'In-app', () =>
              update.mutate({
                event: pref.event,
                field: 'in_app',
                value: !pref.in_app,
              }),
            )}
            {checkbox(pref.email, 'Email', () =>
              update.mutate({
                event: pref.event,
                field: 'email',
                value: !pref.email,
              }),
            )}
            {checkbox(pref.digest, 'Digest', () =>
              update.mutate({
                event: pref.event,
                field: 'digest',
                value: !pref.digest,
              }),
            )}
          </div>
        ))}
      </div>

      {digest && (
        <div className="px-4 py-3 border-t border-neutral-100">
          <h4 className="text-xs font-semibold text-neutral-500 uppercase tracking-wide">
            Today’s digest preview
          </h4>
          {digest.total_unread === 0 ? (
            <p className="text-xs text-neutral-500 mt-1">
              Nothing unread — your digest would be empty.
            </p>
          ) : (
            <pre className="mt-2 whitespace-pre-wrap text-xs text-neutral-600 bg-neutral-50 rounded-md p-2">
              {digest.text}
            </pre>
          )}
        </div>
      )}
    </div>
  );
}
