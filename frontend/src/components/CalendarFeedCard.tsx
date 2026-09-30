import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useQuery, useMutation } from '@tanstack/react-query';
import { calendarFeedApi } from '@/api/phaseE';

/**
 * Calendar subscribe card (Blackboard parity rows #6–7): shows the
 * user's personal ICS feed URL to paste into Google/Outlook/Apple
 * Calendar, with copy-to-clipboard and token rotation.
 */
export function CalendarFeedCard() {
  const { t } = useTranslation();
  const [copied, setCopied] = useState(false);
  const { data } = useQuery({
    queryKey: ['calendar-feed'],
    queryFn: async () => {
      const res = await calendarFeedApi.get();
      return res.data;
    },
  });

  const rotate = useMutation({
    mutationFn: () => calendarFeedApi.rotate(),
    onSuccess: () => setCopied(false),
  });

  const copy = async () => {
    if (!data?.url) return;
    try {
      await navigator.clipboard.writeText(data.url);
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    } catch {
      window.prompt(t('profile.calendarFeedUrl'), data.url);
    }
  };

  return (
    <div className="card p-5">
      <h3 className="text-sm font-semibold text-neutral-900">
        {t('profile.calendarSubscription')}
      </h3>
      <p className="text-xs text-neutral-500 mt-1">
        {t('profile.calendarHint')}
      </p>
      <div className="mt-3 flex items-center gap-2">
        <input
          readOnly
          value={data?.url || t('profile.generating')}
          onFocus={(e) => e.currentTarget.select()}
          className="flex-1 text-xs font-mono text-neutral-600 bg-neutral-50 border border-neutral-200 rounded-lg px-3 py-2"
          aria-label={t('profile.calendarFeedUrl')}
        />
        <button onClick={copy} className="btn-primary text-xs px-3 py-1.5">
          {copied ? t('common.copied') : t('common.copy')}
        </button>
      </div>
      <button
        onClick={() => rotate.mutate()}
        disabled={rotate.isPending}
        className="mt-2.5 text-xs text-neutral-400 hover:text-danger-600 transition-colors"
        title={t('profile.resetFeedHint')}
      >
        {t('profile.resetFeedUrl')}
      </button>
    </div>
  );
}
