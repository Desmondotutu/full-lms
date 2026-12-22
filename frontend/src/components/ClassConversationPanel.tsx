import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';

import {
  collaborationApi,
  isFeatureDisabled,
  type Post,
} from '@/api/collaboration';
import { useToast } from '@/hooks/useToast';

/**
 * Class conversation (P0c, Blackboard parity): the one discussion thread
 * anchored to an assignment or a test, rendered inside that assignment/test
 * rather than in the course Discussions list.
 *
 * The panel is only mounted when the instructor has enabled
 * ``class_conversations_enabled`` on the assignment/test (the coordinator
 * wires the toggle); the server still refuses with 403 when the toggle is
 * off, blind/anonymous grading is on, or the viewer is not enrolled/staff
 * for the offering, and that refusal is shown rather than an empty thread.
 *
 * Opening the panel get-or-creates the thread, so the first viewer (often a
 * student) is its author — locking and deleting other people's posts are
 * therefore staff controls here, gated on ``isStaff`` and enforced again
 * server-side.
 */
export function ClassConversationPanel({
  assignmentId,
  assessmentId,
  isStaff,
}: {
  assignmentId?: number;
  assessmentId?: number;
  isStaff: boolean;
}) {
  const { t } = useTranslation();
  const { toast } = useToast();
  const queryClient = useQueryClient();
  const [body, setBody] = useState('');
  const [replyTo, setReplyTo] = useState<Post | null>(null);

  const anchorKey = assignmentId
    ? `assignment-${assignmentId}`
    : assessmentId
      ? `assessment-${assessmentId}`
      : null;

  const conversationQuery = useQuery({
    queryKey: ['class-conversation', anchorKey],
    queryFn: async () =>
      (
        await (assignmentId
          ? collaborationApi.classConversationForAssignment(assignmentId)
          : collaborationApi.classConversationForAssessment(assessmentId as number))
      ).data,
    enabled: !!anchorKey,
    // A 403 here is a state (toggle off / not enrolled), not a transient
    // failure to retry into.
    retry: false,
  });
  const conversation = conversationQuery.data;

  const postsQuery = useQuery({
    queryKey: ['class-conversation-posts', conversation?.id],
    queryFn: async () =>
      (await collaborationApi.listPosts(conversation?.id as number)).data ?? [],
    enabled: !!conversation?.id,
  });

  const post = useMutation({
    mutationFn: (input: { body: string; parent?: number | null }) =>
      collaborationApi.createPost(conversation?.id as number, input),
    onSuccess: () => {
      setBody('');
      setReplyTo(null);
      queryClient.invalidateQueries({
        queryKey: ['class-conversation-posts', conversation?.id],
      });
    },
    onError: (error: unknown) => {
      const detail = (error as { response?: { data?: { detail?: string } } })
        ?.response?.data?.detail;
      toast(
        detail ??
          t('classConversation.postFailed', {
            defaultValue: 'Could not post to the class conversation.',
          }),
        'error',
      );
    },
  });

  const removePost = useMutation({
    mutationFn: (postId: number) => collaborationApi.deletePost(postId),
    onSuccess: () => {
      queryClient.invalidateQueries({
        queryKey: ['class-conversation-posts', conversation?.id],
      });
      toast(
        t('classConversation.postDeleted', { defaultValue: 'Post deleted.' }),
        'success',
      );
    },
    onError: () => toast(t('common.error'), 'error'),
  });

  const setLocked = useMutation({
    mutationFn: (locked: boolean) =>
      collaborationApi.lockConversation(conversation?.id as number, locked),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['class-conversation', anchorKey] });
    },
    onError: (error: unknown) => {
      const detail = (error as { response?: { data?: { detail?: string } } })
        ?.response?.data?.detail;
      toast(detail ?? t('common.error'), 'error');
    },
  });

  if (!anchorKey) return null;

  if (conversationQuery.isLoading) {
    return (
      <p className="text-sm text-neutral-500">
        {t('classConversation.loading', {
          defaultValue: 'Loading class conversation…',
        })}
      </p>
    );
  }

  if (conversationQuery.isError || !conversation) {
    const detail = (
      conversationQuery.error as { response?: { data?: { detail?: string } } }
    )?.response?.data?.detail;
    return (
      <div className="rounded-lg border border-neutral-200 bg-white p-4">
        <h4 className="text-sm font-semibold text-neutral-800">
          {t('classConversation.title', { defaultValue: 'Class conversation' })}
        </h4>
        <p className="mt-1 text-sm text-neutral-600">
          {isFeatureDisabled(conversationQuery.error)
            ? t('classConversation.disabled', {
                defaultValue:
                  'Class conversations are not enabled for this institution.',
              })
            : (detail ??
              t('classConversation.unavailable', {
                defaultValue: 'The class conversation is not available.',
              }))}
        </p>
      </div>
    );
  }

  const posts = postsQuery.data ?? [];
  const locked = conversation.is_locked || conversation.is_archived;

  return (
    <section className="rounded border border-neutral-200 bg-white">
      <header className="flex items-start justify-between gap-3 border-b border-neutral-200 p-3">
        <div className="min-w-0">
          <h4 className="text-sm font-semibold text-neutral-900">
            {t('classConversation.title', { defaultValue: 'Class conversation' })}
            {locked ? (
              <span className="ml-2 shrink-0 rounded bg-neutral-200 px-1.5 py-0.5 text-[11px] font-normal text-neutral-700">
                {t('classConversation.locked', { defaultValue: 'Locked' })}
              </span>
            ) : null}
          </h4>
          <p className="text-xs text-neutral-500">
            {t('classConversation.subtitle', {
              defaultValue:
                'Questions and discussion about this work, visible to everyone in the course.',
            })}
          </p>
        </div>
        {isStaff ? (
          <button
            type="button"
            disabled={setLocked.isPending}
            onClick={() => setLocked.mutate(!conversation.is_locked)}
            className="shrink-0 rounded border border-neutral-300 px-2 py-1 text-xs text-neutral-700 hover:bg-neutral-100 disabled:opacity-50"
          >
            {conversation.is_locked
              ? t('classConversation.unlock', { defaultValue: 'Unlock' })
              : t('classConversation.lock', { defaultValue: 'Lock' })}
          </button>
        ) : null}
      </header>

      {postsQuery.isLoading ? (
        <p className="p-3 text-sm text-neutral-500">
          {t('classConversation.loadingPosts', { defaultValue: 'Loading posts…' })}
        </p>
      ) : postsQuery.isError ? (
        <p className="p-3 text-sm text-danger-700">{t('common.error')}</p>
      ) : posts.length === 0 ? (
        <p className="p-3 text-sm text-neutral-500">
          {t('classConversation.noPosts', {
            defaultValue: 'No posts yet. Start the conversation below.',
          })}
        </p>
      ) : (
        <ul className="divide-y divide-neutral-100">
          {posts.map((entry: Post) => (
            <li key={entry.id} className="p-3">
              <div className="flex items-start justify-between gap-3">
                <div className="min-w-0">
                  <p className="text-xs font-medium text-neutral-700">
                    {entry.author_name}
                    <span className="font-normal text-neutral-500">
                      {' · '}
                      {new Date(entry.created_at).toLocaleString()}
                    </span>
                    {entry.is_deleted
                      ? ` · ${t('classConversation.deleted', { defaultValue: 'Deleted' })}`
                      : ''}
                    {entry.edited_at
                      ? ` · ${t('classConversation.edited', { defaultValue: 'Edited' })}`
                      : ''}
                  </p>
                  <p
                    className={`mt-1 whitespace-pre-wrap text-sm ${
                      entry.is_deleted
                        ? 'text-neutral-400 line-through'
                        : 'text-neutral-800'
                    }`}
                  >
                    {entry.parent ? <span className="text-neutral-400">↳ </span> : null}
                    {entry.body}
                  </p>
                </div>
                <div className="flex shrink-0 items-center gap-2">
                  {!locked && !entry.is_deleted ? (
                    <button
                      type="button"
                      onClick={() => setReplyTo(entry)}
                      className="text-xs text-neutral-600 hover:text-neutral-900"
                    >
                      {t('classConversation.reply', { defaultValue: 'Reply' })}
                    </button>
                  ) : null}
                  {!entry.is_deleted && (isStaff || entry.can_delete) ? (
                    <button
                      type="button"
                      disabled={removePost.isPending}
                      onClick={() => removePost.mutate(entry.id)}
                      className="text-xs text-danger-700 hover:underline disabled:opacity-50"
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
        <p className="border-t border-neutral-100 p-3 text-sm text-neutral-500">
          {t('classConversation.lockedBody', {
            defaultValue:
              'This conversation is locked. New posts are not accepted.',
          })}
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
            <p className="flex items-center gap-2 text-xs text-neutral-600">
              {t('classConversation.replyingTo', {
                defaultValue: 'Replying to {{name}}',
                name: replyTo.author_name,
              })}
              <button
                type="button"
                onClick={() => setReplyTo(null)}
                className="text-neutral-500 hover:text-neutral-900"
              >
                {t('common.cancel')}
              </button>
            </p>
          ) : null}
          <textarea
            value={body}
            onChange={(event) => setBody(event.target.value)}
            rows={3}
            maxLength={20000}
            placeholder={t('classConversation.composerPlaceholder', {
              defaultValue: 'Ask a question or add to the discussion…',
            })}
            className="w-full rounded border border-neutral-300 px-2 py-1 text-sm"
          />
          <button
            type="submit"
            disabled={post.isPending || !body.trim()}
            className="rounded bg-primary-700 px-3 py-1.5 text-xs font-medium text-white hover:bg-primary-800 disabled:opacity-50"
          >
            {post.isPending
              ? t('common.saving')
              : t('classConversation.post', { defaultValue: 'Post' })}
          </button>
        </form>
      )}
    </section>
  );
}
