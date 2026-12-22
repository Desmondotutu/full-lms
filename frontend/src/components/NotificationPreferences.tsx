import { useEffect, useState } from 'react';
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { notificationPrefsApi } from '@/api/phaseF';
import {
  currentWebPushStatus,
  subscribeWebPush,
  unsubscribeWebPush,
  type WebPushStatus,
} from '@/lib/webPush';

const EVENT_KEYS: Record<string, string> = {
  grade_posted: 'notifications.eventGradePosted',
  announcement: 'notifications.eventAnnouncement',
  enrollment: 'notifications.eventEnrollment',
  add_drop: 'notifications.eventAddDrop',
  deadline: 'notifications.eventDeadline',
  system: 'notifications.eventSystem',
};

/**
 * Per-event notification routing (in-app / email / roll into the daily
 * digest) plus a preview of today's digest. Blackboard "notification
 * settings" parity.
 */
export function NotificationPreferences() {
  const { t } = useTranslation();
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
      <div className="card p-4 mb-6">
        <p className="text-sm text-neutral-500">{t('notifications.loadingSettings')}</p>
      </div>
    );
  }

  const rows = prefs.filter((p) => EVENT_KEYS[p.event]);
  const checkbox = (
    checked: boolean,
    label: string,
    onChange: () => void,
    disabled = false,
  ) => (
    <label
      key={label}
      className="flex items-center gap-1.5 text-xs text-neutral-600"
      title={disabled ? t('notifications.inAppAlwaysOn') : undefined}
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
    <div className="card mb-6">
      <div className="px-5 py-3.5 border-b border-neutral-100">
        <h3 className="text-sm font-semibold text-neutral-900">
          {t('notifications.settings')}
        </h3>
        <p className="text-xs text-neutral-500 mt-0.5">
          {t('notifications.settingsHint')}
        </p>
      </div>

      <div className="px-4 py-2">
        <div className="grid grid-cols-[1fr_repeat(3,minmax(0,5rem))] gap-x-2 py-1.5 text-xs font-medium text-neutral-400 border-b border-neutral-100">
          <span>{t('notifications.event')}</span>
          <span className="text-center">{t('notifications.inApp')}</span>
          <span className="text-center">{t('notifications.email')}</span>
          <span className="text-center">{t('notifications.digest')}</span>
        </div>
        {rows.map((pref) => (
          <div
            key={pref.event}
            className="grid grid-cols-[1fr_repeat(3,minmax(0,5rem))] gap-x-2 items-center py-2 border-b border-neutral-50"
          >
            <span className="text-sm text-neutral-700">
              {t(EVENT_KEYS[pref.event] ?? pref.event)}
            </span>
            {checkbox(pref.in_app, t('notifications.inApp'), () =>
              update.mutate({
                event: pref.event,
                field: 'in_app',
                value: !pref.in_app,
              }),
            )}
            {checkbox(pref.email, t('notifications.email'), () =>
              update.mutate({
                event: pref.event,
                field: 'email',
                value: !pref.email,
              }),
            )}
            {checkbox(pref.digest, t('notifications.digest'), () =>
              update.mutate({
                event: pref.event,
                field: 'digest',
                value: !pref.digest,
              }),
            )}
          </div>
        ))}
      </div>

      <WebPushToggle />

      {digest && (
        <div className="px-5 py-3 border-t border-neutral-100">
          <h4 className="text-xs font-semibold text-neutral-500 uppercase tracking-wide">
            {t('notifications.digestPreview')}
          </h4>
          {digest.total_unread === 0 ? (
            <p className="text-xs text-neutral-500 mt-1">
              {t('notifications.digestEmpty')}
            </p>
          ) : (
            <pre className="mt-2 whitespace-pre-wrap text-xs text-neutral-600 bg-neutral-50 rounded-lg p-3">
              {digest.text}
            </pre>
          )}
        </div>
      )}
    </div>
  );
}


/** Browser push opt-in. Hidden entirely when push is unsupported,
 * unconfigured on the server, or the notifications.push flag is off —
 * never offer a button that cannot work. */
function WebPushToggle() {
  const [status, setStatus] = useState<WebPushStatus | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    currentWebPushStatus().then(setStatus).catch(() => setStatus('unsupported'));
  }, []);

  if (!status || status === 'unsupported' || status === 'unconfigured' || status === 'disabled') {
    return null;
  }
  const subscribed = status === 'subscribed';
  return (
    <div className="px-4 py-3 border-t border-neutral-100 flex items-center justify-between gap-4">
      <div>
        <p className="text-sm text-neutral-700">Browser push notifications</p>
        <p className="text-xs text-neutral-500">
          {status === 'denied'
            ? 'Blocked in your browser settings for this site.'
            : subscribed
              ? 'This browser will receive push notifications.'
              : 'Get notified in this browser even when UTOP is closed.'}
        </p>
      </div>
      <button
        type="button"
        disabled={busy || status === 'denied'}
        onClick={async () => {
          setBusy(true);
          try {
            setStatus(subscribed ? await unsubscribeWebPush() : await subscribeWebPush());
          } finally {
            setBusy(false);
          }
        }}
        className="text-xs px-3 py-1.5 rounded-md font-medium bg-primary-50 text-primary-700 hover:bg-primary-100 disabled:opacity-50"
      >
        {busy ? 'Working…' : subscribed ? 'Turn off' : 'Turn on'}
      </button>
    </div>
  );
}
