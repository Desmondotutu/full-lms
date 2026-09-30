import { useQuery } from '@tanstack/react-query';
import { activityStreamApi, type StreamItem } from '@/api/phaseE';

const kindMeta: Record<string, { icon: string; label: string; tone: string }> = {
  deadline: { icon: '⏰', label: 'Due soon', tone: 'text-amber-600' },
  submission: { icon: '📥', label: 'Submitted', tone: 'text-blue-600' },
  progress: { icon: '✅', label: 'Progress', tone: 'text-green-600' },
  announcement: { icon: '📢', label: 'Announcement', tone: 'text-purple-600' },
  calendar_deadline: { icon: '📅', label: 'Calendar', tone: 'text-neutral-500' },
};

/**
 * Ultra-style activity stream (Blackboard parity row #1): an
 * up-to-the-minute feed of deadlines, submissions, progress and
 * announcements across all of the user's courses.
 */
export function ActivityStreamPanel({ limit = 12 }: { limit?: number }) {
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
    <div className="bg-white border border-neutral-200 rounded-lg">
      <div className="px-4 py-3 border-b border-neutral-100 flex items-center justify-between">
        <h3 className="text-sm font-semibold text-neutral-900">
          Activity stream
        </h3>
        <span className="text-[10px] text-neutral-400">
          auto-refreshes every minute
        </span>
      </div>
      <div className="divide-y divide-neutral-50">
        {isLoading && (
          <p className="px-4 py-6 text-sm text-neutral-400 animate-pulse">
            Loading…
          </p>
        )}
        {!isLoading && items.length === 0 && (
          <p className="px-4 py-6 text-sm text-neutral-400">
            Nothing needs your attention right now.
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
  const meta = kindMeta[item.kind] ?? {
    icon: '•',
    label: item.kind,
    tone: 'text-neutral-500',
  };
  const when = new Date(item.at);
  const isFuture = when.getTime() > Date.now();
  const rel = formatWhen(when, isFuture);

  return (
    <div className="px-4 py-2.5 flex items-start gap-3 hover:bg-neutral-50/60 transition-colors">
      <span className="text-base leading-5" aria-hidden="true">
        {meta.icon}
      </span>
      <div className="flex-1 min-w-0">
        <p className="text-sm text-neutral-800 truncate">
          {item.url ? (
            <a href={item.url} className="hover:underline">
              {item.title}
            </a>
          ) : (
            item.title
          )}
          {item.done && (
            <span className="ml-2 text-[10px] uppercase tracking-wide text-green-600">
              done
            </span>
          )}
        </p>
        <p className="text-xs text-neutral-400 mt-0.5">
          <span className={`font-medium ${meta.tone}`}>{meta.label}</span>
          {item.course && <span> · {item.course}</span>}
          <span> · {rel}</span>
        </p>
      </div>
    </div>
  );
}

function formatWhen(when: Date, future: boolean): string {
  const diffMs = when.getTime() - Date.now();
  const mins = Math.round(Math.abs(diffMs) / 60_000);
  if (mins < 1) return future ? 'now' : 'just now';
  if (mins < 60) return future ? `in ${mins}m` : `${mins}m ago`;
  const hours = Math.round(mins / 60);
  if (hours < 24) return future ? `in ${hours}h` : `${hours}h ago`;
  const days = Math.round(hours / 24);
  return future ? `in ${days}d` : `${days}d ago`;
}
