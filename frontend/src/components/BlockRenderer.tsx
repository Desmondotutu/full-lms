import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import DOMPurify from 'dompurify';
import {
  knowledgeCheckApi,
  type DocumentBlock,
  type KCAnswerResult,
} from '@/api/documents';

/**
 * Learner rendering of Ultra Document blocks (C1/C14): sanitised rich text,
 * file/link/image/divider blocks, and interactive Knowledge Checks with
 * immediate per-question feedback. Attempts/completion are recorded
 * server-side; the correct answers are only revealed in the answer response.
 */
export function BlockRenderer({
  itemId,
  blocks,
}: {
  itemId: number;
  blocks: DocumentBlock[];
}) {
  const { data: status } = useQuery({
    queryKey: ['kc-status', itemId],
    queryFn: async () => (await knowledgeCheckApi.itemStatus(itemId)).data,
    enabled: blocks.some((b) => b.block_type === 'knowledge-check' && b.id),
  });

  return (
    <div className="space-y-4">
      {[...blocks]
        .sort((a, b) => (a.order ?? 0) - (b.order ?? 0))
        .map((block, index) => (
          <BlockView
            key={block.id ?? `block-${index}`}
            block={block}
            itemId={itemId}
            kcStatus={block.id ? status?.blocks[String(block.id)] : undefined}
          />
        ))}
    </div>
  );
}

function BlockView({
  block,
  itemId,
  kcStatus,
}: {
  block: DocumentBlock;
  itemId: number;
  kcStatus?: { attempts: number; completed: boolean };
}) {
  const content = block.content_json ?? {};
  switch (block.block_type) {
    case 'text':
    case 'html':
      return (
        <div
          className="text-sm text-neutral-800 prose prose-sm max-w-none"
          dangerouslySetInnerHTML={{
            __html: DOMPurify.sanitize(content.html ?? ''),
          }}
        />
      );
    case 'divider':
      return <hr className="border-neutral-200" />;
    case 'image':
      return content.image_url || content.url ? (
        <figure>
          <img
            src={content.image_url || content.url}
            alt={content.alt ?? ''}
            className="max-w-full rounded-md border border-neutral-200"
          />
          {content.alt && (
            <figcaption className="text-xs text-neutral-500 mt-1">
              {content.alt}
            </figcaption>
          )}
        </figure>
      ) : null;
    case 'link':
      return content.url ? (
        <p>
          <a
            href={content.url}
            target="_blank"
            rel="noopener noreferrer"
            className="text-sm text-primary-600 hover:text-primary-700 underline"
          >
            {content.label || content.url}
          </a>
        </p>
      ) : null;
    case 'file-upload':
    case 'cloud-upload':
      return content.file_url || content.url ? (
        <p>
          <a
            href={content.file_url || content.url}
            target="_blank"
            rel="noopener noreferrer"
            className="text-sm text-primary-600 hover:text-primary-700 underline"
          >
            📎 {content.label || 'Download file'}
          </a>
        </p>
      ) : null;
    case 'knowledge-check':
      return (
        <KnowledgeCheckBlock block={block} itemId={itemId} status={kcStatus} />
      );
    default:
      return null;
  }
}

function KnowledgeCheckBlock({
  block,
  itemId,
  status,
}: {
  block: DocumentBlock;
  itemId: number;
  status?: { attempts: number; completed: boolean };
}) {
  const questions = block.content_json.questions ?? [];
  const [selected, setSelected] = useState<Record<string, number>>({});
  const [result, setResult] = useState<KCAnswerResult | null>(null);
  const queryClient = useQueryClient();

  const answer = useMutation({
    mutationFn: () => knowledgeCheckApi.answer(block.id as number, selected),
    onSuccess: (res) => {
      setResult(res.data);
      queryClient.invalidateQueries({ queryKey: ['kc-status', itemId] });
    },
  });

  const allAnswered = questions.every((q) => selected[q.id] !== undefined);
  const completed = result?.completed || status?.completed;

  return (
    <fieldset className="border border-primary-200 bg-primary-50/40 rounded-lg p-4">
      <legend className="text-sm font-semibold text-neutral-900 px-1">
        Knowledge Check
        {completed && (
          <span className="ml-2 text-xs font-medium text-green-700 bg-green-100 rounded-full px-2 py-0.5">
            Completed ✓
          </span>
        )}
        {status && status.attempts > 0 && !result && (
          <span className="ml-2 text-xs text-neutral-500">
            {status.attempts} attempt{status.attempts === 1 ? '' : 's'} so far
          </span>
        )}
      </legend>
      <div className="space-y-4">
        {questions.map((question, qi) => {
          const feedback = result?.results.find(
            (r) => r.question_id === question.id,
          );
          return (
            <div key={question.id}>
              <p
                className="text-sm font-medium text-neutral-800 mb-2"
                dangerouslySetInnerHTML={{
                  __html: DOMPurify.sanitize(
                    `${qi + 1}. ${question.prompt}`,
                  ),
                }}
              />
              <div className="space-y-1.5">
                {question.options.map((option, oi) => {
                  const isSelected = selected[question.id] === oi;
                  const isCorrectOption = feedback?.correct_index === oi;
                  return (
                    <label
                      key={oi}
                      className={`flex items-center gap-2 text-sm rounded-md border px-3 py-2 cursor-pointer transition-colors ${
                        feedback && isSelected && feedback.correct
                          ? 'border-green-400 bg-green-50 text-green-900'
                          : feedback && isSelected && !feedback.correct
                            ? 'border-red-400 bg-red-50 text-red-900'
                            : feedback && isCorrectOption
                              ? 'border-green-300 bg-green-50/60'
                              : isSelected
                                ? 'border-primary-400 bg-white'
                                : 'border-neutral-200 bg-white hover:border-primary-300'
                      }`}
                    >
                      <input
                        type="radio"
                        name={`kc-${block.id}-${question.id}`}
                        checked={isSelected}
                        onChange={() =>
                          setSelected((s) => ({ ...s, [question.id]: oi }))
                        }
                      />
                      <span className="flex-1">{option}</span>
                      {feedback && isSelected && (
                        <span aria-live="polite">
                          {feedback.correct ? '✓ Correct' : '✗ Incorrect'}
                        </span>
                      )}
                    </label>
                  );
                })}
              </div>
              {feedback?.explanation && (
                <p
                  className="text-xs text-neutral-600 mt-1.5"
                  dangerouslySetInnerHTML={{
                    __html: DOMPurify.sanitize(feedback.explanation),
                  }}
                />
              )}
            </div>
          );
        })}
      </div>
      {result && (
        <p
          className={`text-sm mt-3 font-medium ${
            result.completed ? 'text-green-700' : 'text-amber-700'
          }`}
          aria-live="polite"
        >
          You scored {result.score}/{result.total}.
          {result.completed
            ? ' Knowledge check complete.'
            : ' Review the feedback and try again.'}
        </p>
      )}
      {block.id ? (
        <button
          type="button"
          onClick={() => answer.mutate()}
          disabled={!allAnswered || answer.isPending}
          className="mt-3 px-4 py-2 text-sm font-medium text-white bg-primary-600 hover:bg-primary-700 rounded-md transition-colors disabled:opacity-50 disabled:cursor-not-allowed"
        >
          {answer.isPending
            ? 'Checking…'
            : result
              ? 'Submit again'
              : 'Check answers'}
        </button>
      ) : (
        <p className="text-xs text-neutral-500 mt-3">
          This linked knowledge check is read-only here.
        </p>
      )}
      {answer.isError && (
        <p className="text-sm text-red-600 mt-2" role="alert">
          Your answers could not be recorded — please try again.
        </p>
      )}
    </fieldset>
  );
}
