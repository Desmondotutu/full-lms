/**
 * Activity Stream page — GLOBAL-VIEWS-SPEC §3.
 *
 * Wraps the live /api/activity-stream/ feed (phaseE) in the §3 chrome:
 * gear (notification preferences), Filter dropdown (default "Show All"),
 * System Notifications button, Recent/Older groups, icon + colored accent
 * bar + bold course link per entry, load-more paging, empty states.
 */
import { useMemo, useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { activityStreamApi, type StreamItem } from '@/api/phaseE';

const PAGE = 25;
const RECENT_WINDOW_MS = 7 * 24 * 3600 * 1000;

const KIND_META: Record<string, { icon: string; bar: string; tone: string }> = {
  deadline: { icon: '⏰', bar: 'bg-amber-400', tone: 'text-amber-700' },
  submission: { icon: '📥', bar: 'bg-primary-500', tone: 'text-primary-700' },
  progress: { icon: '✅', bar: 'bg-green-500', tone: 'text-green-700' },
  announcement: { icon: '📢', bar: 'bg-indigo-400', tone: 'text-indigo-700' },
  calendar_deadline: { icon: '📅', bar: 'bg-neutral-300', tone: 'text-neutral-600' },
};

const FILTER_KINDS: Array<{ value: string; labelKey: string }> = [
  { value: 'all', labelKey: 'stream.filterShowAll' },
  { value: 'deadline', labelKey: 'stream.kind.deadline' },
  { value: 'submission', labelKey: 'stream.kind.submission' },
  { value: 'progress', labelKey: 'stream.kind.progress' },
  { value: 'announcement', labelKey: 'stream.kind.announcement' },
  { value: 'calendar_deadline', labelKey: 'stream.kind.calendar' },
];

export function ActivityStream() {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const [filter, setFilter] = useState('all');
  const [limit, setLimit] = useState(PAGE);

  const { data, isLoading, isFetching } = useQuery({
    queryKey: ['activity-stream', limit],
    queryFn: async () => {
      const res = await activityStreamApi.get(limit);
      return res.data;
    },
    refetchInterval: 60_000,
  });

  const items = useMemo(() => {
    const all = data?.items ?? [];
    return filter === 'all' ? all : all.filter((i) => i.kind === filter);
  }, [data, filter]);

  const now = Date.now();
  const recent = items.filter((i) => now - new Date(i.at).getTime() <= RECENT_WINDOW_MS);
  const older = items.filter((i) => now - new Date(i.at).getTime() > RECENT_WINDOW_MS);
  const canLoadMore = (data?.items?.length ?? 0) >= limit;

  return (
    <div className="max-w-3xl">
      {/* §3.1 header + settings gear (notification preferences live in Profile) */}
      <div className="flex items-center justify-between mb-4">
        <h1 className="text-2xl font-bold text-neutral-900">{t('stream.title')}</h1>
        <button
          onClick={() => navigate('/profile')}
          aria-label={t('notifications.settings')}
          title={t('notifications.settings')}
          className="p-2 rounded-lg text-neutral-500 hover:bg-neutral-100 hover:text-neutral-700 transition-colors"
        >
          <svg className="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true">
            <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={1.8} d="M9.594 3.94c.09-.542.56-.94 1.11-.94h2.593c.55 0 1.02.398 1.11.94l.213 1.281c.063.374.313.686.645.87.074.04.147.083.22.127.324.196.72.257 1.075.124l1.217-.456a1.125 1.125 0 011.37.49l1.296 2.247a1.125 1.125 0 01-.26 1.431l-1.003.827c-.293.24-.438.613-.431.992a6.759 6.759 0 010 .255c-.007.378.138.75.43.99l1.005.828c.424.35.534.954.26 1.43l-1.298 2.247a1.125 1.125 0 01-1.369.491l-1.217-.456c-.355-.133-.75-.072-1.076.124a6.57 6.57 0 01-.22.128c-.331.183-.581.495-.644.869l-.213 1.28c-.09.543-.56.941-1.11.941h-2.594c-.55 0-1.02-.398-1.11-.94l-.213-1.281c-.062-.374-.312-.686-.644-.87a6.52 6.52 0 01-.22-.127c-.325-.196-.72-.257-1.076-.124l-1.217.456a1.125 1.125 0 01-1.369-.49l-1.297-2.247a1.125 1.125 0 01.26-1.431l1.004-.827c.292-.24.437-.613.43-.992a6.932 6.932 0 010-.255c.007-.378-.138-.75-.43-.99l-1.004-.828a1.125 1.125 0 01-.26-1.43l1.297-2.247a1.125 1.125 0 011.37-.491l1.216.456c.356.133.751.072 1.076-.124.072-.044.146-.087.22-.128.332-.183.582-.495.644-.869l.214-1.281z M15 12a3 3 0 11-6 0 3 3 0 016 0z" />
          </svg>
        </button>
      </div>

      {/* §3.2 toolbar — Filter (inline-start) + System Notifications (inline-end) */}
      <div className="flex items-center justify-between gap-3 mb-4">
        <div className="flex items-center gap-2">
          <label htmlFor="stream-filter" className="text-sm text-neutral-600">{t('stream.filter')}</label>
          <select
            id="stream-filter"
            value={filter}
            onChange={(e) => setFilter(e.target.value)}
            className="input h-9 w-44"
          >
            {FILTER_KINDS.map((k) => (
              <option key={k.value} value={k.value}>{t(k.labelKey)}</option>
            ))}
          </select>
        </div>
        <Link
          to="/announcements"
          className="text-sm px-3 py-1.5 border border-neutral-300 rounded-md text-neutral-700 hover:bg-neutral-50 transition-colors"
        >
          {t('stream.systemNotifications')}
        </Link>
      </div>

      {isLoading ? (
        <p className="text-sm text-neutral-500 animate-pulse">{t('common.loading')}</p>
      ) : items.length === 0 ? (
        <div className="p-8 text-center bg-white rounded-lg border border-neutral-200">
          <p className="text-sm text-neutral-500">
            {filter === 'all' ? t('stream.empty') : t('stream.emptyFiltered', { kind: t(FILTER_KINDS.find((k) => k.value === filter)?.labelKey ?? '') })}
          </p>
        </div>
      ) : (
        <>
          <StreamGroup label={t('stream.recent')} items={recent} />
          <StreamGroup label={t('stream.older')} items={older} />
          {canLoadMore && (
            <div className="mt-4 text-center">
              <button
                onClick={() => setLimit((l) => l + PAGE)}
                disabled={isFetching}
                className="px-4 py-2 text-sm font-medium text-primary-700 bg-primary-50 border border-primary-200 rounded-md hover:bg-primary-100 disabled:opacity-60 transition-colors"
              >
                {isFetching ? t('stream.loadingMore') : t('stream.loadMore')}
              </button>
            </div>
          )}
        </>
      )}
    </div>
  );
}

function StreamGroup({ label, items }: { label: string; items: StreamItem[] }) {
  if (items.length === 0) return null;
  return (
    <section className="mb-6" aria-label={label}>
      <h2 className="text-xs font-semibold uppercase tracking-wider text-neutral-400 mb-2">{label}</h2>
      <ul className="space-y-2">
        {items.map((item, idx) => (
          <StreamRow key={`${item.kind}-${item.at}-${idx}`} item={item} />
        ))}
      </ul>
    </section>
  );
}

function StreamRow({ item }: { item: StreamItem }) {
  const { t, i18n } = useTranslation();
  const meta = KIND_META[item.kind] ?? {
    icon: '•', bar: 'bg-neutral-300', tone: 'text-neutral-500',
  };
  const when = new Date(item.at);
  const dateLabel = when.toLocaleDateString(i18n.language, {
    month: 'short', day: 'numeric', year: 'numeric',
  });

  return (
    <li className={`flex items-stretch gap-3 bg-white border border-neutral-200 rounded-lg overflow-hidden`}>
      <span aria-hidden="true" className={`w-1 shrink-0 ${meta.bar}`} />
      <div className="flex items-start gap-3 flex-1 px-3 py-2.5">
        <span className="text-base leading-6" aria-hidden="true">{meta.icon}</span>
        <div className="min-w-0">
          <p className="text-xs text-neutral-400">{dateLabel}</p>
          <p className="text-sm text-neutral-800">
            {item.url ? (
              <a href={item.url} className="hover:underline">{item.title}</a>
            ) : (
              item.title
            )}
            {item.done && (
              <span className="ml-2 text-[10px] uppercase tracking-wide text-success-700">{t('stream.done')}</span>
            )}
          </p>
          <p className="text-xs text-neutral-500 mt-0.5">
            <span className={`font-medium ${meta.tone}`}>{t(`stream.kind.${item.kind === 'calendar_deadline' ? 'calendar' : item.kind}`, { defaultValue: item.kind })}</span>
            {item.course && (
              <>
                {' · '}
                {item.url ? (
                  <a href={item.url} className="font-semibold text-neutral-900 hover:underline">{item.course}</a>
                ) : (
                  <span className="font-semibold text-neutral-900">{item.course}</span>
                )}
              </>
            )}
          </p>
        </div>
      </div>
    </li>
  );
}
