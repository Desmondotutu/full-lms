import { useState } from 'react';
import { useQuery, useMutation } from '@tanstack/react-query';
import { calendarFeedApi } from '@/api/phaseE';

/**
 * Calendar subscribe card (Blackboard parity rows #6–7): shows the
 * user's personal ICS feed URL to paste into Google/Outlook/Apple
 * Calendar, with copy-to-clipboard and token rotation.
 */
export function CalendarFeedCard() {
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
      window.prompt('Copy your calendar feed URL:', data.url);
    }
  };

  return (
    <div className="bg-white border border-neutral-200 rounded-lg p-4">
      <h3 className="text-sm font-semibold text-neutral-900">
        📅 Calendar subscription
      </h3>
      <p className="text-xs text-neutral-500 mt-1">
        Paste this URL into Google Calendar, Outlook, or Apple Calendar to
        see your course deadlines and events automatically.
      </p>
      <div className="mt-3 flex items-center gap-2">
        <input
          readOnly
          value={data?.url || 'Generating…'}
          onFocus={(e) => e.currentTarget.select()}
          className="flex-1 text-xs font-mono text-neutral-600 bg-neutral-50 border border-neutral-200 rounded px-2 py-1.5"
          aria-label="Calendar feed URL"
        />
        <button
          onClick={copy}
          className="text-xs px-3 py-1.5 bg-primary-600 text-white rounded-md hover:bg-primary-700 transition-colors"
        >
          {copied ? 'Copied!' : 'Copy'}
        </button>
      </div>
      <button
        onClick={() => rotate.mutate()}
        disabled={rotate.isPending}
        className="mt-2 text-[11px] text-neutral-400 hover:text-red-500 transition-colors"
        title="Generates a new token; the old feed URL stops working"
      >
        Reset feed URL
      </button>
    </div>
  );
}
