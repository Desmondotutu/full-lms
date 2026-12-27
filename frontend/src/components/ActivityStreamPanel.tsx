import { useQuery } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { activityStreamApi, type StreamItem } from '@/api/phaseE';
import { plainText } from '@/lib/plainText';

const kindMeta: Record<string, { icon: string; labelKey: string; tone: string }> = {
  deadline: { icon: '⏰', labelKey: 'stream.kind.deadline', tone: 'text-warning-600' },
  submission: { icon: '📥', labelKey: 'stream.kind.submission', tone: 'text-primary-700' },
  progress: { icon: '✅', labelKey: 'stream.kind.progress', tone: 'text-success-700' },
  announcement: { icon: '📢', labelKey: 'stream.kind.announcement', tone: 'text-primary-700' },
  calendar_deadline: { icon: '📅', labelKey: 'stream.kind.calendar', tone: 'text-neutral-500' },
};

/**
 * Ultra-style activity stream (Blackboard parity row #1): an
 * up-to-the-minute feed of deadlines, submissions, progress and
 * announcements across all of the user's courses.
 */
export function ActivityStreamPanel({ limit = 12 }: { limit?: number }) {
  const { t } = useTranslation();
  const { data, isLoading } = useQuery({
    queryKey: ['activity-stream', limit],
    queryFn: async () => {
      const res = await activityStreamApi.get(limit);
      return res.data;
    },
    refetchInterval: 60_000,
  });

  const items = data?.items ?? [];

  return (
    <div className="card">
      <div className="px-4 py-3 border-b border-neutral-100 flex items-center justify-between">
        <h3 className="text-sm font-semibold text-neutral-900">
          {t('stream.title')}
        </h3>
        <span className="text-[10px] text-neutral-400">
          {t('stream.autoRefresh')}
        </span>
      </div>
      <div className="divide-y divide-neutral-50">
        {isLoading && (
          <p className="px-4 py-6 text-sm text-neutral-400 animate-pulse">
            {t('common.loading')}
          </p>
        )}
        {!isLoading && items.length === 0 && (
          <p className="px-4 py-6 text-sm text-neutral-400">
            {t('stream.empty')}
          </p>
        )}
        {items.map((item, idx) => (
          <StreamRow key={`${item.kind}-${idx}`} item={item} />
        ))}
      </div>
    </div>
  );
}

function StreamRow({ item }: { item: StreamItem }) {
  const { t, i18n } = useTranslation();
  const meta = kindMeta[item.kind] ?? {
    icon: '•',
    labelKey: '',
    tone: 'text-neutral-500',
  };
  const when = new Date(item.at);
  const isFuture = when.getTime() > Date.now();
  const rel = formatWhen(when, isFuture, i18n.language);

  return (
    <div className="px-4 py-2.5 flex items-start gap-3 hover:bg-neutral-50/60 transition-colors">
      <span className="text-base leading-5" aria-hidden="true">
        {meta.icon}
      </span>
      <div className="flex-1 min-w-0">
        <p className="text-sm text-neutral-800 truncate">
          {item.url ? (
            <a href={item.url} className="hover:underline">
              {plainText(item.title)}
            </a>
          ) : (
            plainText(item.title)
          )}
          {item.done && (
            <span className="ml-2 text-[10px] uppercase tracking-wide text-success-700">
              {t('stream.done')}
            </span>
          )}
        </p>
        <p className="text-xs text-neutral-400 mt-0.5">
          <span className={`font-medium ${meta.tone}`}>
            {meta.labelKey ? t(meta.labelKey, { defaultValue: item.kind }) : item.kind}
          </span>
          {item.course && <span> · {item.course}</span>}
          <span> · {rel}</span>
        </p>
      </div>
    </div>
  );
}

/** Relative time in the active locale via Intl.RelativeTimeFormat (spec §5.9). */
function formatWhen(when: Date, future: boolean, locale: string): string {
  const rtf = new Intl.RelativeTimeFormat(locale, { numeric: 'auto' });
  const diffMs = when.getTime() - Date.now();
  const mins = Math.round(Math.abs(diffMs) / 60_000);
  const sign = future ? 1 : -1;
  if (mins < 1) return rtf.format(0, 'minute');
  if (mins < 60) return rtf.format(sign * mins, 'minute');
  const hours = Math.round(mins / 60);
  if (hours < 24) return rtf.format(sign * hours, 'hour');
  const days = Math.round(hours / 24);
  return rtf.format(sign * days, 'day');
}
