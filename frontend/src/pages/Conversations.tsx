/**
 * Conversations (Phase 4, Sprint 19, task 2) and notification preferences
 * (task 4).
 *
 * One page per audience rather than four: the four kinds differ in *access*,
 * not in shape, and a learner should not have to learn where journals live as
 * opposed to discussions. What the page must make visible is the access rule
 * — a journal is not in anybody else's list, a locked thread says so, and a
 * wiki shows its revision history because that history is the point of a wiki.
 *
 * The preferences tab is here for the same reason: "email me about this" is a
 * setting you reach from the thing it governs.
 */
import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import {
  collaborationApi,
  isFeatureDisabled,
  type Conversation,
  type ConversationKind,
  type Post,
  type WikiRevision,
} from '@/api/collaboration';
import { unpackList } from '@/api/pagination';
import { ConversationGradingPanel } from '@/components/ConversationGradingPanel';
import { useToast } from '@/hooks/useToast';

const NO_CONVERSATIONS: Conversation[] = [];
const NO_POSTS: Post[] = [];
const NO_REVISIONS: WikiRevision[] = [];

const KIND_LABEL: Record<ConversationKind, string> = {
  discussion: 'Discussion',
  journal: 'Journal',
  blog: 'Blog',
  wiki: 'Wiki',
};

const KIND_STYLE: Record<ConversationKind, string> = {
  discussion: 'bg-blue-100 text-blue-800',
  journal: 'bg-purple-100 text-purple-800',
  blog: 'bg-emerald-100 text-emerald-800',
  wiki: 'bg-amber-100 text-amber-800',
};

type Tab = 'conversations' | 'preferences';

function ConversationList({ onOpen }: { onOpen: (id: number) => void }) {
  const [kind, setKind] = useState<ConversationKind | 'all'>('all');

  const query = useQuery({
    queryKey: ['conversations', kind],
    queryFn: async () =>
      unpackList(
        (await collaborationApi.listConversations(
          kind === 'all' ? undefined : { kind },
        )).data,
      ) as Conversation[],
  });

  const rows = query.data ?? NO_CONVERSATIONS;

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap gap-2">
        {(['all', 'discussion', 'journal', 'blog', 'wiki'] as const).map((option) => (
          <button
            key={option}
            type="button"
            onClick={() => setKind(option)}
            aria-pressed={kind === option}
            className={`rounded px-2 py-1 text-xs ${kind === option
              ? 'bg-primary-700 text-white'
              : 'bg-neutral-100 text-neutral-700 hover:bg-neutral-200'}`}
          >
            {option === 'all' ? 'All' : KIND_LABEL[option]}
          </button>
        ))}
      </div>

      {query.isError && isFeatureDisabled(query.error) ? (
        <p className="text-sm text-neutral-600">
          The communications suite is not enabled for this institution yet. An institution
          administrator can switch it on under feature flags.
        </p>
      ) : query.isLoading ? (
        <p className="text-sm text-neutral-500">Loading conversations…</p>
      ) : rows.length === 0 ? (
        <p className="text-sm text-neutral-600">No conversations here yet.</p>
      ) : (
        <ul className="divide-y divide-neutral-100 rounded border border-neutral-200 bg-white">
          {rows.map((conversation) => (
            <li key={conversation.id}>
              <button
                type="button"
                onClick={() => onOpen(conversation.id)}
                className="flex w-full items-start gap-3 px-3 py-2 text-left hover:bg-neutral-50"
              >
                <span className={`shrink-0 rounded px-2 py-0.5 text-xs ${
                  KIND_STYLE[conversation.kind]}`}>
                  {KIND_LABEL[conversation.kind]}
                </span>
                <span className="min-w-0 flex-1">
                  <span className="block truncate text-sm font-medium text-neutral-900">
                    {conversation.title}
                  </span>
                  <span className="block truncate text-xs text-neutral-500">
                    {conversation.author_name}
                    {conversation.course_code ? ` · ${conversation.course_code}` : ''}
                    {conversation.is_locked ? ' · locked' : ''}
                    {conversation.visibility === 'participants' ? ' · participants only' : ''}
                    {conversation.is_graded
                      ? ` · graded · ${conversation.points_possible ?? ''} points`
                      : ''}
                    {conversation.my_grade?.score
                      ? ` · your grade ${conversation.my_grade.score}`
                      : ''}
                    {conversation.group_name
                      ? ` · group journal (${conversation.group_name})`
                      : ''}
                  </span>
                </span>
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

function WikiHistory({ conversation }: { conversation: Conversation }) {
  const { toast } = useToast();
  const queryClient = useQueryClient();

  const query = useQuery({
    queryKey: ['wiki-revisions', conversation.id],
    queryFn: async () =>
      (await collaborationApi.listRevisions(conversation.id)).data ?? NO_REVISIONS,
    enabled: conversation.kind === 'wiki',
  });

  const restore = useMutation({
    mutationFn: async (number: number) =>
      (await collaborationApi.restoreRevision(conversation.id, number)).data,
    onSuccess: () => {
      toast(
        'Revision restored — the earlier text was appended as a new revision, '
        + 'nothing was overwritten.',
        'success',
      );
      queryClient.invalidateQueries({ queryKey: ['wiki-revisions', conversation.id] });
      queryClient.invalidateQueries({ queryKey: ['conversation-posts', conversation.id] });
    },
    onError: (error: unknown) => {
      toast(
        (error as { response?: { data?: { detail?: string } } })?.response?.data?.detail
          ?? 'Could not restore that revision',
        'error',
      );
    },
  });

  const revisions = query.data ?? NO_REVISIONS;
  if (query.isLoading) {
    return <p className="text-sm text-neutral-500">Loading history…</p>;
  }
  return (
    <aside className="w-full shrink-0 space-y-2 rounded border border-neutral-200 bg-neutral-50 p-3 text-sm lg:w-72">
      <h3 className="font-medium text-neutral-800">Revision history</h3>
      {revisions.length === 0 ? (
        <p className="text-xs text-neutral-600">No saves yet.</p>
      ) : (
        <ol className="space-y-2">
          {revisions.map((revision) => (
            <li key={revision.id} className="rounded bg-white p-2 text-xs ring-1 ring-neutral-200">
              <div className="flex items-center justify-between gap-2">
                <span className="font-medium text-neutral-800">
                  r{revision.number}
                  {revision.is_current ? (
                    <span className="ml-1 rounded bg-emerald-100 px-1 text-emerald-800">current</span>
                  ) : null}
                </span>
                {!revision.is_current && revision.number > 0 &&
                 conversation.can_moderate ? (
                  <button
                    type="button"
                    className="text-primary-700 hover:underline"
                    onClick={() => restore.mutate(revision.number)}
                  >
                    Restore
                  </button>
                ) : null}
              </div>
              {revision.summary ? (
                <p className="mt-1 text-neutral-600">{revision.summary}</p>
              ) : null}
              <p className="mt-1 text-neutral-400">
                {revision.author_name} · {new Date(revision.created_at).toLocaleDateString()}
              </p>
            </li>
          ))}
        </ol>
      )}
    </aside>
  );
}

function Thread({ id, onBack }: { id: number; onBack: () => void }) {
  const { toast } = useToast();
  const queryClient = useQueryClient();
  const [body, setBody] = useState('');

  const conversationQuery = useQuery({
    queryKey: ['conversation', id],
    queryFn: async () => (await collaborationApi.getConversation(id)).data,
  });
  const postsQuery = useQuery({
    queryKey: ['conversation-posts', id],
    queryFn: async () =>
      (await collaborationApi.listPosts(id)).data ?? NO_POSTS,
  });

  const post = useMutation({
    mutationFn: async () =>
      (await collaborationApi.createPost(id, { body })).data,
    onSuccess: () => {
      setBody('');
      queryClient.invalidateQueries({ queryKey: ['conversation-posts', id] });
      queryClient.invalidateQueries({ queryKey: ['conversations'] });
    },
    onError: (error: unknown) => {
      const data = (error as { response?: { data?: { detail?: string } } })?.response?.data;
      toast(data?.detail ?? 'Your post was not sent', 'error');
    },
  });

  const conversation = conversationQuery.data;
  const posts = postsQuery.data ?? NO_POSTS;

  if (conversationQuery.isLoading) {
    return <p className="text-sm text-neutral-500">Loading conversation…</p>;
  }
  if (!conversation) {
    return <p className="text-sm text-neutral-600">That conversation is not available.</p>;
  }

  return (
    <div className="space-y-4">
      <div className="flex items-start justify-between gap-3">
        <div>
          <button type="button" onClick={onBack} className="text-xs text-primary-700 hover:underline">
            ← All conversations
          </button>
          <h2 className="text-lg font-semibold text-neutral-900">{conversation.title}</h2>
          <p className="text-xs text-neutral-500">
            {KIND_LABEL[conversation.kind]} · {conversation.author_name}
            {conversation.is_locked ? ' · locked' : ''}
          </p>
        </div>
        {conversation.can_moderate ? (
          <button
            type="button"
            className="rounded bg-neutral-100 px-2 py-1 text-xs text-neutral-700"
            onClick={() => collaborationApi.lockConversation(conversation.id, !conversation.is_locked)}
          >
            {conversation.is_locked ? 'Unlock' : 'Lock'}
          </button>
        ) : null}
      </div>

      <ConversationGradingPanel conversation={conversation} />

      <div className="flex flex-col gap-4 lg:flex-row">
        <div className="min-w-0 flex-1 space-y-3">
          <ul className="space-y-3">
            {posts.map((entry) => (
              <li key={entry.id} className="rounded border border-neutral-200 bg-white p-3">
                <p className="text-xs text-neutral-500">
                  {entry.author_name} · {new Date(entry.created_at).toLocaleString()}
                </p>
                <p className={`mt-1 whitespace-pre-wrap text-sm ${entry.is_deleted
                  ? 'italic text-neutral-400' : 'text-neutral-800'}`}>
                  {entry.is_deleted ? 'Removed by a moderator' : entry.body}
                </p>
                {entry.mentions.length > 0 ? (
                  <p className="mt-1 text-xs text-primary-700">
                    mentioned {entry.mentions.map((m) => `@${m.display_name}`).join(', ')}
                  </p>
                ) : null}
              </li>
            ))}
          </ul>

          {conversation.can_post ? (
            <form
              className="space-y-2"
              onSubmit={(event) => {
                event.preventDefault();
                if (body.trim()) post.mutate();
              }}
            >
              <textarea
                value={body}
                onChange={(event) => setBody(event.target.value)}
                rows={3}
                aria-label="Write a reply"
                placeholder={
                  conversation.kind === 'journal'
                    ? 'Write your reflection… use @name to mention someone'
                    : 'Write a reply… use @name to mention someone'
                }
                className="w-full rounded border border-neutral-300 p-2 text-sm"
              />
              <button
                type="submit"
                disabled={!body.trim() || post.isPending}
                className="rounded bg-primary-700 px-3 py-1.5 text-sm font-medium text-white disabled:opacity-50"
              >
                {post.isPending ? 'Posting…' : 'Post'}
              </button>
            </form>
          ) : (
            <p className="rounded bg-neutral-100 p-3 text-xs text-neutral-600">
              {conversation.is_locked || conversation.is_archived
                ? 'This conversation is closed for new posts.'
                : 'You do not have permission to post here.'}
            </p>
          )}
        </div>

        {conversation.kind === 'wiki' ? <WikiHistory conversation={conversation} /> : null}
      </div>
    </div>
  );
}

function PreferenceMatrix() {
  const { toast } = useToast();
  const queryClient = useQueryClient();

  const query = useQuery({
    queryKey: ['notification-preferences'],
    queryFn: async () => (await collaborationApi.getNotificationPreferences()).data,
  });

  const save = useMutation({
    mutationFn: async (payload: {
      category: string;
      channel: 'in_app' | 'email' | 'push' | 'sms';
      is_enabled: boolean;
    }) => {
      // Read the current matrix, apply one cell, write it back. The endpoint
      // upserts only the cells it is given, so a one-cell change cannot
      // silently reset the quiet hours on another.
      const current = query.data?.matrix[payload.category]?.[payload.channel];
      await collaborationApi.saveNotificationPreferences([
        {
          ...payload,
          quiet_start: current?.quiet_start ?? null,
          quiet_end: current?.quiet_end ?? null,
        },
      ]);
    },
    onSuccess: () => {
      toast('Preferences saved', 'success');
      queryClient.invalidateQueries({ queryKey: ['notification-preferences'] });
    },
    onError: () => toast('Could not save that preference', 'error'),
  });

  const matrix = query.data?.matrix;
  const categories = query.data?.categories ?? [];
  const channels = query.data?.channels ?? [];

  if (query.isLoading) {
    return <p className="text-sm text-neutral-500">Loading preferences…</p>;
  }
  if (!matrix) {
    return <p className="text-sm text-neutral-600">Preferences are unavailable.</p>;
  }

  return (
    <div className="space-y-4">
      <p className="text-sm text-neutral-600">
        Turn each channel on or off per kind of activity. A quiet window defers
        anything that is not security; it never drops it. Cells marked “default”
        have not been changed by you.
      </p>
      <div className="overflow-x-auto rounded border border-neutral-200 bg-white">
        <table className="w-full text-sm">
          <thead>
            <tr className="border-b border-neutral-200 text-left">
              <th scope="col" className="px-3 py-2 font-medium text-neutral-700">Activity</th>
              {channels.map((channel) => (
                <th key={channel} scope="col" className="px-3 py-2 font-medium text-neutral-700">
                  {channel === 'in_app' ? 'In-app' : channel === 'email' ? 'Email'
                    : channel === 'push' ? 'Push' : 'SMS'}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {categories.map((category) => (
              <tr key={category.value} className="border-b border-neutral-100 last:border-0">
                <th scope="row" className="px-3 py-2 text-left font-normal text-neutral-800">
                  {category.label}
                </th>
                {channels.map((channel) => {
                  const cell = matrix[category.value]?.[channel];
                  if (!cell) return <td key={channel} className="px-3 py-2" />;
                  return (
                    <td key={channel} className="px-3 py-2">
                      <label className="flex items-center gap-2">
                        <input
                          type="checkbox"
                          checked={cell.enabled}
                          onChange={(event) =>
                            save.mutate({
                              category: category.value,
                              channel,
                              is_enabled: event.target.checked,
                            })}
                        />
                        <span className="text-xs text-neutral-500">
                          {cell.default ? 'default' : 'set by you'}
                        </span>
                      </label>
                      {cell.quiet_start && cell.quiet_end ? (
                        <span className="mt-1 block text-xs text-neutral-500">
                          quiet {cell.quiet_start}–{cell.quiet_end} UTC
                        </span>
                      ) : null}
                    </td>
                  );
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

export default function Conversations() {
  const [tab, setTab] = useState<Tab>('conversations');
  const [openId, setOpenId] = useState<number | null>(null);

  return (
    <div className="space-y-6 p-6">
      <header>
        <h1 className="text-xl font-semibold text-neutral-900">Conversations</h1>
        <p className="text-sm text-neutral-600">
          Discussions, journals, blogs and course wikis — with the notification
          channels that decide how they reach you.
        </p>
      </header>

      <div className="flex gap-2 border-b border-neutral-200">
        {(['conversations', 'preferences'] as const).map((option) => (
          <button
            key={option}
            type="button"
            onClick={() => { setTab(option); setOpenId(null); }}
            aria-pressed={tab === option}
            className={`-mb-px border-b-2 px-3 py-2 text-sm ${tab === option
              ? 'border-primary-700 font-medium text-neutral-900'
              : 'border-transparent text-neutral-600 hover:text-neutral-900'}`}
          >
            {option === 'conversations' ? 'Conversations' : 'Notification preferences'}
          </button>
        ))}
      </div>

      {tab === 'preferences' ? (
        <PreferenceMatrix />
      ) : openId ? (
        <Thread id={openId} onBack={() => setOpenId(null)} />
      ) : (
        <ConversationList onOpen={setOpenId} />
      )}
    </div>
  );
}