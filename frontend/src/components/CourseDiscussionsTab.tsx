import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';

import {
  collaborationApi,
  isFeatureDisabled,
  type Conversation,
  type ConversationKind,
  type Post,
} from '@/api/collaboration';
import { groupsApi } from '@/api/groups';
import { unpackList } from '@/api/pagination';
import { ConversationGradingPanel } from '@/components/ConversationGradingPanel';
import { useToast } from '@/hooks/useToast';

/**
 * The Discussions tab: the course's forums, journals, wikis and blogs.
 *
 * They are one capability with four access rules (see
 * ``collaboration.conversations``), so they share one screen — a learner
 * should not have to learn that journals live somewhere else. What the screen
 * has to make visible is the *access rule*: a journal is never in anybody
 * else's list, a locked thread says so and refuses posts, and a wiki keeps its
 * revision history because that history is the point of a wiki.
 *
 * Only threads whose home offering is this course (or that were pulled into it)
 * are listed: the API's ``course_offering`` filter does that, and it is a
 * server-side scope rather than a client-side filter of everything the caller
 * can see.
 *
 * The communications suite is behind a feature flag. When it is off the tab
 * says so, because an empty thread list would read as "no discussions yet".
 */

const KINDS: ConversationKind[] = ['discussion', 'journal', 'blog', 'wiki'];

const KIND_STYLE: Record<ConversationKind, string> = {
  discussion: 'bg-blue-100 text-blue-800',
  journal: 'bg-purple-100 text-purple-800',
  blog: 'bg-emerald-100 text-emerald-800',
  wiki: 'bg-amber-100 text-amber-800',
};

export function CourseDiscussionsTab({
  offeringIds,
  offerings = [],
  canPost,
  canModerate,
}: {
  offeringIds: number[];
  offerings?: { id: number; section: string; term_name?: string }[];
  /** False for a viewer with no standing in the course (read-only). */
  canPost: boolean;
  /** Staff in this offering: may lock, archive and pin. */
  canModerate: boolean;
}) {
  const { t } = useTranslation();
  const { toast } = useToast();
  const queryClient = useQueryClient();

  const [offeringId, setOfferingId] = useState(offeringIds[0] ?? 0);
  const activeOfferingId = offeringIds.includes(offeringId) ? offeringId : offeringIds[0] ?? 0;
  const [kind, setKind] = useState<ConversationKind>('discussion');
  const [openThread, setOpenThread] = useState<Conversation | null>(null);
  const [showNew, setShowNew] = useState(false);

  const kindLabels: Record<ConversationKind, string> = {
    discussion: t('courseDiscussions.kindDiscussion'),
    journal: t('courseDiscussions.kindJournal'),
    blog: t('courseDiscussions.kindBlog'),
    wiki: t('courseDiscussions.kindWiki'),
  };

  const listQuery = useQuery({
    queryKey: ['course-discussions', activeOfferingId, kind],
    queryFn: async () =>
      unpackList(
        (await collaborationApi.listConversations({
          course_offering: String(activeOfferingId),
          kind,
        })).data,
      ) as Conversation[],
    enabled: !!activeOfferingId,
  });

  const createThread = useMutation({
    mutationFn: (data: {
      title: string;
      description: string;
      points_possible?: string | null;
      grade_weight?: string | null;
      group_id?: number | null;
    }) =>
      collaborationApi.createConversation({
        kind,
        title: data.title,
        description: data.description,
        course_offering: activeOfferingId,
        points_possible: data.points_possible ?? null,
        grade_weight: data.grade_weight ?? null,
        group_id: data.group_id ?? null,
      }),
    onSuccess: () => {
      setShowNew(false);
      queryClient.invalidateQueries({ queryKey: ['course-discussions', activeOfferingId] });
      toast(t('courseDiscussions.threadCreated'), 'success');
    },
    onError: (error: unknown) => {
      const detail = (error as { response?: { data?: { detail?: string } } })?.response?.data?.detail;
      toast(detail ?? t('courseDiscussions.threadCreateFailed'), 'error');
    },
  });

  const moderate = useMutation({
    mutationFn: (input: { id: number; action: 'lock' | 'unlock' | 'archive' | 'unarchive' }) =>
      input.action === 'lock' || input.action === 'unlock'
        ? collaborationApi.lockConversation(input.id, input.action === 'lock')
        : collaborationApi.archiveConversation(input.id, input.action === 'archive'),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['course-discussions', activeOfferingId] });
      toast(t('courseDiscussions.moderated'), 'success');
    },
    onError: () => toast(t('common.error'), 'error'),
  });

  if (!activeOfferingId) {
    return (
      <div className="rounded-lg border border-neutral-200 bg-white p-10 text-center">
        <p className="text-sm text-neutral-600">{t('courseDiscussions.noOffering')}</p>
      </div>
    );
  }

  if (listQuery.isError && isFeatureDisabled(listQuery.error)) {
    return (
      <div className="rounded-lg border border-neutral-200 bg-white p-6">
        <h3 className="text-sm font-semibold text-neutral-800">
          {t('courseDiscussions.disabledTitle')}
        </h3>
        <p className="mt-2 text-sm text-neutral-600">{t('courseDiscussions.disabledBody')}</p>
      </div>
    );
  }

  const threads = listQuery.data ?? [];

  return (
    <section className="space-y-4">
      <header className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-2">
          <div role="tablist" aria-label={t('courseDiscussions.kindFilter')} className="flex gap-1">
            {KINDS.map((option) => (
              <button
                key={option}
                type="button"
                role="tab"
                aria-selected={kind === option}
                onClick={() => {
                  setKind(option);
                  setOpenThread(null);
                }}
                className={`rounded px-2 py-1 text-xs ${
                  kind === option
                    ? 'bg-primary-700 text-white'
                    : 'bg-neutral-100 text-neutral-700 hover:bg-neutral-200'
                }`}
              >
                {kindLabels[option]}
              </button>
            ))}
          </div>
          {offerings.length > 1 ? (
            <label className="text-xs text-neutral-600">
              {t('courseDiscussions.section')}
              <select
                value={activeOfferingId}
                onChange={(event) => {
                  setOfferingId(Number(event.target.value));
                  setOpenThread(null);
                }}
                className="ml-1 rounded border border-neutral-300 px-2 py-1 text-xs"
              >
                {offerings.map((row) => (
                  <option key={row.id} value={row.id}>
                    {row.section}
                    {row.term_name ? ` · ${row.term_name}` : ''}
                  </option>
                ))}
              </select>
            </label>
          ) : null}
        </div>

        {canPost ? (
          <button
            type="button"
            onClick={() => setShowNew((open) => !open)}
            className="rounded bg-primary-700 px-3 py-1.5 text-xs font-medium text-white hover:bg-primary-800"
          >
            {t('courseDiscussions.newThread')}
          </button>
        ) : null}
      </header>

      {showNew && canPost ? (
        <NewThreadForm
          kind={kind}
          kindLabel={kindLabels[kind]}
          offeringId={activeOfferingId}
          canModerate={canModerate}
          pending={createThread.isPending}
          onCancel={() => setShowNew(false)}
          onSubmit={(values) => createThread.mutate(values)}
        />
      ) : null}

      {openThread ? (
        <Thread
          conversation={openThread}
          onClose={() => setOpenThread(null)}
        />
      ) : listQuery.isLoading ? (
        <p className="text-sm text-neutral-500">{t('courseDiscussions.loading')}</p>
      ) : listQuery.isError ? (
        <p className="text-sm text-danger-700">{t('common.error')}</p>
      ) : threads.length === 0 ? (
        <div className="rounded-lg border border-neutral-200 bg-white p-10 text-center">
          <h3 className="text-sm font-semibold text-neutral-800">
            {t('courseDiscussions.emptyTitle', { kind: kindLabels[kind] })}
          </h3>
          <p className="mx-auto mt-1 max-w-sm text-sm text-neutral-500">
            {canPost ? t('courseDiscussions.emptyBody') : t('courseDiscussions.emptyBodyReadOnly')}
          </p>
        </div>
      ) : (
        <ul className="divide-y divide-neutral-100 rounded border border-neutral-200 bg-white">
          {threads.map((thread) => (
            <li key={thread.id} className="flex items-start gap-3 px-3 py-2">
              <button
                type="button"
                onClick={() => setOpenThread(thread)}
                className="min-w-0 flex-1 text-left"
              >
                <span className="flex items-center gap-2">
                  <span className={`shrink-0 rounded px-2 py-0.5 text-xs ${KIND_STYLE[thread.kind]}`}>
                    {kindLabels[thread.kind]}
                  </span>
                  <span className="truncate text-sm font-medium text-neutral-900">
                    {thread.title}
                  </span>
                  {thread.is_pinned ? (
                    <span className="shrink-0 text-xs text-neutral-500">
                      {t('courseDiscussions.pinned')}
                    </span>
                  ) : null}
                  {thread.is_locked ? (
                    <span className="shrink-0 rounded bg-neutral-200 px-1.5 text-[11px] text-neutral-700">
                      {t('courseDiscussions.locked')}
                    </span>
                  ) : null}
                  {thread.is_archived ? (
                    <span className="shrink-0 rounded bg-neutral-200 px-1.5 text-[11px] text-neutral-700">
                      {t('courseDiscussions.archived')}
                    </span>
                  ) : null}
                  {thread.is_graded ? (
                    <span className="shrink-0 rounded bg-blue-100 px-1.5 text-[11px] text-blue-800">
                      {t('courseDiscussions.gradedPoints', {
                        defaultValue: 'Graded · {{points}} points',
                        points: thread.points_possible ?? '',
                      })}
                      {thread.my_grade?.score
                        ? ` · ${t('courseDiscussions.yourScore', {
                            defaultValue: 'you: {{score}}',
                            score: thread.my_grade.score,
                          })}`
                        : ''}
                    </span>
                  ) : null}
                  {thread.group_name ? (
                    <span className="shrink-0 rounded bg-purple-100 px-1.5 text-[11px] text-purple-800">
                      {thread.group_name}
                    </span>
                  ) : null}
                </span>
                <span className="mt-0.5 block truncate text-xs text-neutral-500">
                  {thread.author_name ?? '—'}
                  {thread.description ? ` · ${thread.description}` : ''}
                  {thread.visibility === 'participants'
                    ? ` · ${t('courseDiscussions.participantsOnly')}`
                    : ''}
                </span>
              </button>
              {canModerate ? (
                <div className="flex shrink-0 items-center gap-2">
                  <button
                    type="button"
                    onClick={() =>
                      moderate.mutate({
                        id: thread.id,
                        action: thread.is_locked ? 'unlock' : 'lock',
                      })
                    }
                    className="text-xs text-neutral-600 hover:text-neutral-900"
                  >
                    {thread.is_locked
                      ? t('courseDiscussions.unlock')
                      : t('courseDiscussions.lock')}
                  </button>
                  <button
                    type="button"
                    onClick={() =>
                      moderate.mutate({
                        id: thread.id,
                        action: thread.is_archived ? 'unarchive' : 'archive',
                      })
                    }
                    className="text-xs text-neutral-600 hover:text-neutral-900"
                  >
                    {thread.is_archived
                      ? t('courseDiscussions.unarchive')
                      : t('courseDiscussions.archive')}
                  </button>
                </div>
              ) : null}
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

function NewThreadForm({
  kind,
  kindLabel,
  offeringId,
  canModerate,
  pending,
  onCancel,
  onSubmit,
}: {
  kind: ConversationKind;
  kindLabel: string;
  offeringId: number;
  /** Staff: may create graded threads and assign a group journal. */
  canModerate: boolean;
  pending: boolean;
  onCancel: () => void;
  onSubmit: (values: {
    title: string;
    description: string;
    points_possible?: string | null;
    grade_weight?: string | null;
    group_id?: number | null;
  }) => void;
}) {
  const { t } = useTranslation();
  const [title, setTitle] = useState('');
  const [description, setDescription] = useState('');
  const [points, setPoints] = useState('');
  const [weight, setWeight] = useState('');
  const [groupId, setGroupId] = useState('');

  const gradeable = canModerate && (kind === 'discussion' || kind === 'journal');
  const groupsQuery = useQuery({
    queryKey: ['course-groups', offeringId],
    queryFn: async () => unpackList((await groupsApi.list(offeringId)).data),
    enabled: gradeable && kind === 'journal',
  });
  const groups = (groupsQuery.data ?? []).flatMap((set) =>
    (set.groups ?? []).map((group) => ({
      id: group.id,
      label: `${set.name} / ${group.name}`,
    })),
  );

  return (
    <form
      className="space-y-3 rounded border border-neutral-200 bg-neutral-50 p-3"
      onSubmit={(event) => {
        event.preventDefault();
        if (!title.trim()) return;
        onSubmit({
          title: title.trim(),
          description: description.trim(),
          points_possible: gradeable ? points.trim() || null : null,
          grade_weight: gradeable ? weight.trim() || null : null,
          group_id: gradeable && groupId ? Number(groupId) : null,
        });
      }}
    >
      <h4 className="text-sm font-semibold text-neutral-800">
        {t('courseDiscussions.newThreadKind', { kind: kindLabel })}
      </h4>
      <label className="block text-xs text-neutral-600">
        {t('courseDiscussions.titleLabel')}
        <input
          value={title}
          onChange={(event) => setTitle(event.target.value)}
          required
          maxLength={200}
          className="mt-1 w-full rounded border border-neutral-300 px-2 py-1 text-sm"
        />
      </label>
      <label className="block text-xs text-neutral-600">
        {t('courseDiscussions.descriptionLabel')}
        <textarea
          value={description}
          onChange={(event) => setDescription(event.target.value)}
          rows={2}
          className="mt-1 w-full rounded border border-neutral-300 px-2 py-1 text-sm"
        />
      </label>
      {gradeable ? (
        <div className="flex flex-wrap gap-3">
          <label className="text-xs text-neutral-600">
            {t('courseDiscussions.pointsPossible', {
              defaultValue: 'Points possible',
            })}
            <input
              value={points}
              onChange={(event) => setPoints(event.target.value)}
              inputMode="decimal"
              placeholder={t('courseDiscussions.ungradedHint', {
                defaultValue: 'Blank = ungraded',
              })}
              className="mt-1 block w-36 rounded border border-neutral-300 px-2 py-1 text-sm"
            />
          </label>
          <label className="text-xs text-neutral-600">
            {t('courseDiscussions.gradeWeight', {
              defaultValue: 'Gradebook weight %',
            })}
            <input
              value={weight}
              onChange={(event) => setWeight(event.target.value)}
              inputMode="decimal"
              placeholder={t('courseDiscussions.gradeWeightHint', {
                defaultValue: 'Defaults to points',
              })}
              className="mt-1 block w-36 rounded border border-neutral-300 px-2 py-1 text-sm"
            />
          </label>
          {kind === 'journal' ? (
            <label className="text-xs text-neutral-600">
              {t('courseDiscussions.assignToGroup', {
                defaultValue: 'Assign to course group',
              })}
              <select
                value={groupId}
                onChange={(event) => setGroupId(event.target.value)}
                className="mt-1 block rounded border border-neutral-300 px-2 py-1 text-sm"
              >
                <option value="">
                  {t('courseDiscussions.noGroup', {
                    defaultValue: 'No group (private journal)',
                  })}
                </option>
                {groups.map((group) => (
                  <option key={group.id} value={group.id}>
                    {group.label}
                  </option>
                ))}
              </select>
              <span className="mt-1 block max-w-xs text-[11px] text-neutral-500">
                {t('courseDiscussions.groupJournalHint', {
                  defaultValue:
                    'Group members read and post; grades stay per-member and private. For an individual graded journal, open the student\u2019s journal and set points there.',
                })}
              </span>
            </label>
          ) : null}
        </div>
      ) : null}
      <div className="flex items-center gap-2">
        <button
          type="submit"
          disabled={pending || !title.trim()}
          className="rounded bg-primary-700 px-3 py-1.5 text-xs font-medium text-white hover:bg-primary-800 disabled:opacity-50"
        >
          {pending ? t('common.saving') : t('courseDiscussions.createThread')}
        </button>
        <button
          type="button"
          onClick={onCancel}
          className="rounded border border-neutral-300 bg-white px-3 py-1.5 text-xs text-neutral-700 hover:bg-neutral-100"
        >
          {t('common.cancel')}
        </button>
      </div>
    </form>
  );
}

function Thread({
  conversation,
  onClose,
}: {
  conversation: Conversation;
  onClose: () => void;
}) {
  const { t } = useTranslation();
  const { toast } = useToast();
  const queryClient = useQueryClient();
  const [body, setBody] = useState('');
  const [replyTo, setReplyTo] = useState<Post | null>(null);

  const postsQuery = useQuery({
    queryKey: ['course-discussion-posts', conversation.id],
    queryFn: async () =>
      (await collaborationApi.listPosts(conversation.id)).data ?? [],
  });

  const post = useMutation({
    mutationFn: (input: { body: string; parent?: number | null }) =>
      collaborationApi.createPost(conversation.id, input),
    onSuccess: () => {
      setBody('');
      setReplyTo(null);
      queryClient.invalidateQueries({ queryKey: ['course-discussion-posts', conversation.id] });
      queryClient.invalidateQueries({ queryKey: ['course-discussions'] });
    },
    onError: (error: unknown) => {
      // A locked or archived thread is refused with the reason; showing the
      // generic error would leave the author retyping into the same refusal.
      const detail = (error as { response?: { data?: { detail?: string } } })?.response?.data?.detail;
      toast(detail ?? t('courseDiscussions.postFailed'), 'error');
    },
  });

  const removePost = useMutation({
    mutationFn: (postId: number) => collaborationApi.deletePost(postId),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['course-discussion-posts', conversation.id] });
      toast(t('courseDiscussions.postDeleted'), 'success');
    },
    onError: () => toast(t('common.error'), 'error'),
  });

  const posts = postsQuery.data ?? [];
  const locked = conversation.is_locked || conversation.is_archived;

  const wikiQuery = useQuery({
    queryKey: ['course-wiki-revisions', conversation.id],
    queryFn: async () => (await collaborationApi.listRevisions(conversation.id)).data ?? [],
    enabled: conversation.kind === 'wiki',
  });

  const saveRevision = useMutation({
    mutationFn: (input: { body: string; summary: string }) =>
      collaborationApi.saveRevision(conversation.id, {
        body: input.body,
        summary: input.summary,
      }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['course-wiki-revisions', conversation.id] });
      toast(t('courseDiscussions.revisionSaved'), 'success');
    },
    onError: () => toast(t('courseDiscussions.postFailed'), 'error'),
  });

  const [wikiBody, setWikiBody] = useState('');
  const [wikiSummary, setWikiSummary] = useState('');

  return (
    <section className="rounded border border-neutral-200 bg-white">
      <header className="flex items-start justify-between gap-3 border-b border-neutral-200 p-3">
        <div className="min-w-0">
          <h4 className="truncate text-sm font-semibold text-neutral-900">{conversation.title}</h4>
          <p className="text-xs text-neutral-500">
            {conversation.author_name ?? '—'}
            {conversation.is_locked ? ` · ${t('courseDiscussions.locked')}` : ''}
            {conversation.is_archived ? ` · ${t('courseDiscussions.archived')}` : ''}
          </p>
          {conversation.description ? (
            <p className="mt-1 text-xs text-neutral-600">{conversation.description}</p>
          ) : null}
        </div>
        <button
          type="button"
          onClick={onClose}
          aria-label={t('courseDiscussions.closeThread')}
          className="shrink-0 rounded border border-neutral-300 px-2 py-1 text-xs text-neutral-700 hover:bg-neutral-100"
        >
          ✕
        </button>
      </header>

      <div className="border-b border-neutral-100 p-3 empty:hidden">
        <ConversationGradingPanel conversation={conversation} />
      </div>

      {conversation.kind === 'wiki' ? (
        <div className="space-y-2 border-b border-neutral-100 p-3">
          <h5 className="text-xs font-semibold text-neutral-700">
            {t('courseDiscussions.revisions')}
          </h5>
          <ul className="text-xs text-neutral-600">
            {(wikiQuery.data ?? []).map((revision) => (
              <li key={revision.id}>
                #{revision.number} · {revision.summary || t('courseDiscussions.noSummary')} ·{' '}
                {revision.author_name ?? '—'}
              </li>
            ))}
          </ul>
          {!locked ? (
            <form
              className="space-y-2"
              onSubmit={(event) => {
                event.preventDefault();
                if (!wikiBody.trim()) return;
                saveRevision.mutate({ body: wikiBody.trim(), summary: wikiSummary.trim() });
                setWikiBody('');
                setWikiSummary('');
              }}
            >
              <input
                value={wikiSummary}
                onChange={(event) => setWikiSummary(event.target.value)}
                placeholder={t('courseDiscussions.revisionSummary')}
                className="w-full rounded border border-neutral-300 px-2 py-1 text-xs"
              />
              <textarea
                value={wikiBody}
                onChange={(event) => setWikiBody(event.target.value)}
                rows={3}
                placeholder={t('courseDiscussions.wikiBody')}
                className="w-full rounded border border-neutral-300 px-2 py-1 text-sm"
              />
              <button
                type="submit"
                disabled={saveRevision.isPending || !wikiBody.trim()}
                className="rounded bg-primary-700 px-3 py-1.5 text-xs font-medium text-white hover:bg-primary-800 disabled:opacity-50"
              >
                {saveRevision.isPending ? t('common.saving') : t('courseDiscussions.saveRevision')}
              </button>
            </form>
          ) : null}
        </div>
      ) : null}

      {postsQuery.isLoading ? (
        <p className="p-3 text-sm text-neutral-500">{t('courseDiscussions.loading')}</p>
      ) : posts.length === 0 ? (
        <p className="p-3 text-sm text-neutral-500">{t('courseDiscussions.noPosts')}</p>
      ) : (
        <ul className="divide-y divide-neutral-100">
          {posts.map((entry) => (
            <li key={entry.id} className="p-3">
              <div className="flex items-start justify-between gap-3">
                <div className="min-w-0">
                  <p className="text-xs font-medium text-neutral-700">
                    {entry.author_name}
                    {entry.is_deleted ? ` · ${t('courseDiscussions.deleted')}` : ''}
                    {entry.edited_at ? ` · ${t('courseDiscussions.edited')}` : ''}
                  </p>
                  <p
                    className={`mt-1 whitespace-pre-wrap text-sm ${
                      entry.is_deleted ? 'text-neutral-400 line-through' : 'text-neutral-800'
                    }`}
                  >
                    {entry.parent ? <span className="text-neutral-400">↳ </span> : null}
                    {entry.body}
                  </p>
                </div>
                <div className="flex shrink-0 items-center gap-2">
                  {!locked ? (
                    <button
                      type="button"
                      onClick={() => setReplyTo(entry)}
                      className="text-xs text-neutral-600 hover:text-neutral-900"
                    >
                      {t('courseDiscussions.reply')}
                    </button>
                  ) : null}
                  {entry.can_delete ? (
                    <button
                      type="button"
                      onClick={() => removePost.mutate(entry.id)}
                      className="text-xs text-danger-700 hover:underline"
                    >
                      {t('common.delete')}
                    </button>
                  ) : null}
                </div>
              </div>
            </li>
          ))}
        </ul>
      )}

      {locked ? (
        <p className="border-t border-neutral-100 p-3 text-xs text-neutral-500">
          {conversation.is_archived
            ? t('courseDiscussions.archivedHint')
            : t('courseDiscussions.lockedHint')}
        </p>
      ) : (
        <form
          className="space-y-2 border-t border-neutral-100 p-3"
          onSubmit={(event) => {
            event.preventDefault();
            if (!body.trim()) return;
            post.mutate({ body: body.trim(), parent: replyTo?.id ?? null });
          }}
        >
          {replyTo ? (
            <p className="text-xs text-neutral-500">
              {t('courseDiscussions.replyingTo', { author: replyTo.author_name })}
              <button
                type="button"
                onClick={() => setReplyTo(null)}
                className="ml-2 text-neutral-600 underline"
              >
                {t('common.cancel')}
              </button>
            </p>
          ) : null}
          <label className="block text-xs text-neutral-600">
            {t('courseDiscussions.postLabel')}
            <textarea
              value={body}
              onChange={(event) => setBody(event.target.value)}
              rows={3}
              className="mt-1 w-full rounded border border-neutral-300 px-2 py-1 text-sm"
            />
          </label>
          <button
            type="submit"
            disabled={post.isPending || !body.trim()}
            className="rounded bg-primary-700 px-3 py-1.5 text-xs font-medium text-white hover:bg-primary-800 disabled:opacity-50"
          >
            {post.isPending ? t('courseDiscussions.posting') : t('courseDiscussions.post')}
          </button>
        </form>
      )}
    </section>
  );
}
