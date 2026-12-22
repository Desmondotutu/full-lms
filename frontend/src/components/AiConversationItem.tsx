/**
 * AI Conversation as a placeable course item (P2 item 8, audit C12).
 *
 * Three pieces, wired by CourseDetail (see integration snippet in the
 * P2 report — CourseDetail itself is owned by another workstream):
 *
 * - {@link AiConversationCreateForm} — instructor creates the item in a
 *   module: title + focus prompt (stored in the item `body`). The focus
 *   steers the tutor; answers still come only from published course
 *   material (`ai/tutor.py` grounding is unchanged).
 * - {@link AiConversationChat} — the student inline chat. Threads are
 *   `TutorConversation` rows linked to the item (`content_item`), so
 *   instructor review can filter to exactly this item.
 * - {@link AiConversationReviewPanel} — instructor thread review for
 *   one item: list, transcript, mark reviewed.
 */
import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  aiOperationsApi,
  asRefusal,
  type TutorMessage,
} from '@/api/aiOperations';
import { contentItemsApi } from '@/api/courses';

// ── Create-item flow ─────────────────────────────────────────────────────────

export function AiConversationCreateForm({
  moduleId,
  onCreated,
  onCancel,
}: {
  moduleId: number;
  onCreated?: (itemId: number) => void;
  onCancel?: () => void;
}) {
  const [title, setTitle] = useState('AI Conversation');
  const [focus, setFocus] = useState('');
  const [published, setPublished] = useState(true);
  const [error, setError] = useState('');

  const create = useMutation({
    mutationFn: async () =>
      (
        await contentItemsApi.create({
          module: moduleId,
          title: title.trim() || 'AI Conversation',
          content_type: 'ai_conversation',
          body: focus.trim(),
          is_published: published,
        } as never)
      ).data,
    onSuccess: (item) => onCreated?.(item.id),
    onError: (e) => setError(asRefusal(e).detail),
  });

  return (
    <div className="space-y-3 rounded-lg border border-neutral-200 p-4">
      <h3 className="text-sm font-semibold">New AI Conversation</h3>
      <p className="text-sm text-neutral-600">
        Students chat with a tutor that answers only from this course&apos;s
        published material. The focus below steers the conversation; it is
        not shown to students as course content.
      </p>
      <label className="block text-sm">
        <span className="font-medium">Title</span>
        <input
          value={title}
          onChange={(e) => setTitle(e.target.value)}
          className="mt-1 w-full rounded border px-2 py-1 text-sm"
        />
      </label>
      <label className="block text-sm">
        <span className="font-medium">Conversation focus</span>
        <textarea
          value={focus}
          onChange={(e) => setFocus(e.target.value)}
          rows={3}
          placeholder="e.g. Focus on the nine hazard classes and an example of each."
          className="mt-1 w-full rounded border px-2 py-1 text-sm"
        />
      </label>
      <label className="flex items-center gap-2 text-sm">
        <input
          type="checkbox"
          checked={published}
          onChange={(e) => setPublished(e.target.checked)}
        />
        Published (students can open it; the module must be published too)
      </label>
      {error && (
        <p role="alert" className="text-sm text-amber-800">
          {error}
        </p>
      )}
      <div className="flex gap-2">
        <button
          type="button"
          disabled={create.isPending || !title.trim()}
          onClick={() => create.mutate()}
          className="rounded bg-indigo-700 px-3 py-1.5 text-sm font-medium text-white disabled:opacity-50"
        >
          Create AI Conversation
        </button>
        {onCancel && (
          <button
            type="button"
            onClick={onCancel}
            className="rounded border px-3 py-1.5 text-sm"
          >
            Cancel
          </button>
        )}
      </div>
    </div>
  );
}

// ── Student inline chat ──────────────────────────────────────────────────────

interface Turn {
  question: string;
  answer?: TutorMessage;
  error?: string;
}

export function AiConversationChat({
  offeringId,
  itemId,
  title,
}: {
  offeringId: number;
  itemId: number;
  title?: string;
}) {
  const [question, setQuestion] = useState('');
  const [conversation, setConversation] = useState<number | undefined>();
  const [turns, setTurns] = useState<Turn[]>([]);

  const ask = useMutation({
    mutationFn: async (q: string) =>
      (await aiOperationsApi.askTutor(offeringId, q, conversation, itemId))
        .data,
    onSuccess: (data, q) => {
      setConversation(data.conversation_id);
      setTurns((t) => [...t, { question: q, answer: data.answer }]);
      setQuestion('');
    },
    onError: (e, q) =>
      setTurns((t) => [...t, { question: q, error: asRefusal(e).detail }]),
  });

  return (
    <div className="space-y-3 rounded-lg border border-neutral-200 p-4">
      <div>
        <h3 className="text-sm font-semibold">{title || 'AI Conversation'}</h3>
        <p className="text-xs text-neutral-500">
          Answers come from this course&apos;s published material and cite
          it. Your instructor can read this conversation.
        </p>
      </div>
      {turns.length > 0 && (
        <ul className="space-y-3 text-sm">
          {turns.map((turn, i) => (
            <li key={i} className="space-y-1">
              <p className="rounded bg-neutral-50 p-2">
                <span className="text-xs uppercase text-neutral-500">
                  You
                </span>
                <br />
                {turn.question}
              </p>
              {turn.answer && (
                <p
                  className={`rounded p-2 ${
                    turn.answer.blocked ? 'bg-amber-50' : 'bg-indigo-50/60'
                  }`}
                >
                  <span className="text-xs uppercase text-neutral-500">
                    Tutor
                    {turn.answer.blocked
                      ? ` · declined (${turn.answer.guardrail})`
                      : ''}
                    {turn.answer.model_name
                      ? ` · ${turn.answer.model_name}`
                      : ''}
                  </span>
                  <br />
                  {turn.answer.body}
                  {turn.answer.citations.length > 0 && (
                    <span className="mt-1 block text-xs text-neutral-600">
                      From:{' '}
                      {turn.answer.citations.map((c) => c.title).join(', ')}
                    </span>
                  )}
                </p>
              )}
              {turn.error && (
                <p role="alert" className="text-sm text-amber-800">
                  {turn.error}
                </p>
              )}
            </li>
          ))}
        </ul>
      )}
      <div className="flex gap-2">
        <input
          value={question}
          onChange={(e) => setQuestion(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter' && question.trim() && !ask.isPending) {
              ask.mutate(question.trim());
            }
          }}
          placeholder="Ask about this topic…"
          aria-label="Ask the AI tutor"
          className="flex-1 rounded border px-2 py-1.5 text-sm"
        />
        <button
          type="button"
          disabled={ask.isPending || !question.trim()}
          onClick={() => ask.mutate(question.trim())}
          className="rounded bg-indigo-700 px-3 py-1.5 text-sm font-medium text-white disabled:opacity-50"
        >
          {ask.isPending ? 'Asking…' : 'Ask'}
        </button>
      </div>
    </div>
  );
}

// ── Instructor thread review ─────────────────────────────────────────────────

export function AiConversationReviewPanel({
  offeringId,
  itemId,
}: {
  offeringId: number;
  itemId: number;
}) {
  const [openThread, setOpenThread] = useState<number | null>(null);
  const queryClient = useQueryClient();

  const threads = useQuery({
    queryKey: ['ai-conversation-threads', offeringId, itemId],
    queryFn: async () =>
      (await aiOperationsApi.tutorThreads(offeringId, itemId)).data,
    retry: false,
  });
  const transcript = useQuery({
    queryKey: ['ai-tutor-thread', openThread],
    queryFn: async () =>
      (await aiOperationsApi.tutorTranscript(openThread as number)).data
        .messages,
    enabled: openThread !== null,
  });
  const review = useMutation({
    mutationFn: async (id: number) =>
      (await aiOperationsApi.reviewTutorThread(id)).data,
    onSuccess: () =>
      queryClient.invalidateQueries({
        queryKey: ['ai-conversation-threads', offeringId, itemId],
      }),
  });

  if (threads.isError) {
    return (
      <p className="text-sm text-amber-800">
        {asRefusal(threads.error).detail}
      </p>
    );
  }
  const rows = threads.data?.threads ?? [];
  return (
    <div className="space-y-3 rounded-lg border border-neutral-200 p-4">
      <h3 className="text-sm font-semibold">
        Student conversations on this item
      </h3>
      {rows.length === 0 && (
        <p className="text-sm text-neutral-500">
          No student has used this AI Conversation yet.
        </p>
      )}
      {rows.length > 0 && (
        <table className="w-full text-sm">
          <thead>
            <tr className="border-b text-left text-xs uppercase text-neutral-500">
              <th className="py-2">Student</th>
              <th>Turns</th>
              <th>Declined</th>
              <th>Reviewed</th>
              <th />
            </tr>
          </thead>
          <tbody>
            {rows.map((thread) => (
              <tr
                key={thread.conversation_id}
                className="border-b border-neutral-100"
              >
                <td className="py-2 font-medium">{thread.student_name}</td>
                <td>{thread.message_count}</td>
                <td>
                  {thread.blocked_count > 0 ? (
                    <span className="text-amber-700">
                      {thread.blocked_count}
                    </span>
                  ) : (
                    <span className="text-neutral-400">0</span>
                  )}
                </td>
                <td>{thread.reviewed ? 'yes' : 'not yet'}</td>
                <td className="space-x-2 py-2 text-right">
                  <button
                    type="button"
                    className="text-xs text-indigo-700 underline"
                    onClick={() =>
                      setOpenThread(
                        openThread === thread.conversation_id
                          ? null
                          : thread.conversation_id,
                      )
                    }
                  >
                    {openThread === thread.conversation_id
                      ? 'Hide'
                      : 'Transcript'}
                  </button>
                  {!thread.reviewed && (
                    <button
                      type="button"
                      className="text-xs text-indigo-700 underline"
                      disabled={review.isPending}
                      onClick={() => review.mutate(thread.conversation_id)}
                    >
                      Mark reviewed
                    </button>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {openThread !== null && transcript.data && (
        <ul className="space-y-2 text-sm">
          {transcript.data.map((message) => (
            <li
              key={message.id}
              className={`rounded p-2 ${
                message.blocked ? 'bg-amber-100' : 'bg-neutral-50'
              }`}
            >
              <span className="text-xs uppercase text-neutral-500">
                {message.role}
                {message.blocked
                  ? ` · declined (${message.guardrail})`
                  : ''}
              </span>
              <p className="mt-1">{message.body}</p>
              {message.citations.length > 0 && (
                <p className="mt-1 text-xs text-neutral-600">
                  From: {message.citations.map((c) => c.title).join(', ')}
                </p>
              )}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
