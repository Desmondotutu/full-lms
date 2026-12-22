import { useQuery } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';

import {
  questionAnalysisApi,
  type QuestionAnalysisRow,
} from '@/api/questionAnalysis';

/**
 * Question Analysis panel (staff): how each question performed across
 * graded attempts — difficulty (p-value), discrimination index and the
 * per-option response distribution, with review flags for questions
 * that look broken rather than merely hard.
 *
 * Self-contained: pass an assessment id and drop it into a tab or
 * modal. The endpoint requires `assessment.grade`; a caller without it
 * gets the error state, so only mount this on staff surfaces.
 *
 * Shares its query key with the summary table in TestResults, so a
 * regrade there refreshes this panel too.
 */

// Review thresholds. Deliberately stricter than the backend's
// easy/medium/hard labels (>80 / 30–80 / <30): a flag means "look at
// this question", not "this question is hard".
const TOO_HARD_P = 0.2;
const TOO_EASY_P = 0.95;
const LOW_DISCRIMINATION = 0.1;

type Flag = 'tooHard' | 'tooEasy' | 'negativeDiscrimination' | 'lowDiscrimination';

function flagsFor(row: QuestionAnalysisRow): Flag[] {
  const flags: Flag[] = [];
  const p = row.difficulty_pct / 100;
  if (p < TOO_HARD_P) flags.push('tooHard');
  if (p > TOO_EASY_P) flags.push('tooEasy');
  if (row.discrimination !== null) {
    if (row.discrimination < 0) flags.push('negativeDiscrimination');
    else if (row.discrimination < LOW_DISCRIMINATION) {
      flags.push('lowDiscrimination');
    }
  }
  return flags;
}

const FLAG_STYLES: Record<Flag, string> = {
  tooHard: 'bg-red-100 text-red-800',
  tooEasy: 'bg-amber-100 text-amber-800',
  negativeDiscrimination: 'bg-red-100 text-red-800',
  lowDiscrimination: 'bg-amber-100 text-amber-800',
};

function difficultyBarClass(p: number): string {
  if (p < TOO_HARD_P) return 'bg-red-500';
  if (p > TOO_EASY_P) return 'bg-amber-500';
  return 'bg-primary-500';
}

function discriminationClass(row: QuestionAnalysisRow): string {
  if (row.discrimination === null) return 'text-neutral-500';
  if (row.discrimination < 0) return 'font-medium text-red-700';
  if (row.discrimination < LOW_DISCRIMINATION) {
    return 'font-medium text-amber-700';
  }
  return 'text-neutral-800';
}

export function QuestionAnalysisPanel({
  assessmentId,
}: {
  assessmentId: number;
}) {
  const { t } = useTranslation();

  const query = useQuery({
    queryKey: ['test-question-analysis', assessmentId],
    queryFn: async () => (await questionAnalysisApi.get(assessmentId)).data,
  });
  const analysis = query.data;

  const flagLabels: Record<Flag, string> = {
    tooHard: t('tests.qaFlagTooHard', { defaultValue: 'Very hard' }),
    tooEasy: t('tests.qaFlagTooEasy', { defaultValue: 'Very easy' }),
    negativeDiscrimination: t('tests.qaFlagNegativeDiscrimination', {
      defaultValue: 'Negative discrimination',
    }),
    lowDiscrimination: t('tests.qaFlagLowDiscrimination', {
      defaultValue: 'Low discrimination',
    }),
  };

  if (query.isLoading) {
    return (
      <p className="text-sm text-neutral-500">
        {t('tests.qaLoading', { defaultValue: 'Loading question analysis…' })}
      </p>
    );
  }

  if (query.isError || !analysis) {
    return (
      <div className="rounded border border-neutral-200 bg-neutral-50 p-4 text-center">
        <p className="text-sm text-danger-700">
          {t('tests.qaError', {
            defaultValue: 'Could not load question analysis.',
          })}
        </p>
        <button
          type="button"
          onClick={() => query.refetch()}
          className="mt-2 rounded border border-neutral-300 px-2 py-1 text-xs text-neutral-700 hover:bg-neutral-100"
        >
          {t('tests.qaRetry', { defaultValue: 'Retry' })}
        </button>
      </div>
    );
  }

  if (analysis.graded_attempts === 0 || analysis.questions.length === 0) {
    return (
      <div className="rounded border border-neutral-200 bg-neutral-50 p-4 text-center">
        <h3 className="text-sm font-semibold text-neutral-800">
          {t('tests.questionAnalysis', { defaultValue: 'Question analysis' })}
        </h3>
        <p className="mt-1 text-sm text-neutral-500">
          {analysis.graded_attempts === 0
            ? t('tests.qaNoAttempts', {
                defaultValue:
                  'No graded attempts yet. Question statistics appear once attempts have been graded.',
              })
            : t('tests.qaNoQuestions', {
                defaultValue:
                  'No scored questions to analyse for this assessment.',
              })}
        </p>
      </div>
    );
  }

  const flaggedCount = analysis.questions.filter(
    (row) => flagsFor(row).length > 0,
  ).length;

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h3 className="text-sm font-semibold text-neutral-800">
          {t('tests.questionAnalysis', { defaultValue: 'Question analysis' })}
          <span className="ms-2 text-xs font-normal text-neutral-500">
            {t('tests.qaAttemptsAnalysed', {
              count: analysis.graded_attempts,
              defaultValue: '{{count}} graded attempt(s) analysed',
            })}
            {' · '}
            {t('tests.qaQuestionCount', {
              count: analysis.questions.length,
              defaultValue: '{{count}} question(s)',
            })}
            {flaggedCount > 0 ? (
              <>
                {' · '}
                <span className="font-medium text-amber-700">
                  {t('tests.qaFlaggedCount', {
                    count: flaggedCount,
                    defaultValue: '{{count}} flagged for review',
                  })}
                </span>
              </>
            ) : null}
          </span>
        </h3>
      </div>

      {analysis.status === 'not_enough_data' ? (
        <p className="rounded border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-800">
          {t('tests.qaNotEnoughData', {
            defaultValue:
              'Fewer than four graded attempts: difficulty is shown, but discrimination needs more data before it means anything.',
          })}
        </p>
      ) : null}

      <div className="overflow-x-auto">
        <table className="w-full text-left text-xs">
          <thead>
            <tr className="border-b border-neutral-200 text-neutral-500">
              <th scope="col" className="py-1.5 pe-2 font-medium">
                #
              </th>
              <th scope="col" className="py-1.5 pe-2 font-medium">
                {t('tests.question', { defaultValue: 'Question' })}
              </th>
              <th scope="col" className="py-1.5 pe-2 font-medium">
                {t('tests.attempts', { defaultValue: 'Attempts' })}
              </th>
              <th scope="col" className="min-w-36 py-1.5 pe-2 font-medium">
                {t('tests.qaDifficultyP', {
                  defaultValue: 'Difficulty (p-value)',
                })}
              </th>
              <th scope="col" className="py-1.5 pe-2 font-medium">
                {t('tests.discrimination', { defaultValue: 'Discrimination' })}
              </th>
              <th scope="col" className="min-w-56 py-1.5 pe-2 font-medium">
                {t('tests.qaResponses', { defaultValue: 'Responses' })}
              </th>
              <th scope="col" className="py-1.5 font-medium">
                {t('tests.qaFlags', { defaultValue: 'Flags' })}
              </th>
            </tr>
          </thead>
          <tbody>
            {analysis.questions.map((row, index) => (
              <QuestionRow
                key={row.question_id}
                row={row}
                index={index}
                flagLabels={flagLabels}
              />
            ))}
          </tbody>
        </table>
      </div>

      <div className="rounded border border-neutral-200 bg-neutral-50 px-3 py-2 text-xs text-neutral-600">
        <p className="font-medium text-neutral-700">
          {t('tests.qaLegendTitle', { defaultValue: 'How to read this' })}
        </p>
        <ul className="mt-1 list-disc space-y-0.5 ps-4">
          <li>
            {t('tests.qaLegendDifficulty', {
              defaultValue:
                'Difficulty (p-value) is the average score on the question: 1.00 means everyone scored full marks. Flagged below 0.20 (very hard — check the key and teaching) or above 0.95 (very easy — it separates nobody).',
            })}
          </li>
          <li>
            {t('tests.qaLegendDiscrimination', {
              defaultValue:
                'Discrimination is the correlation between this question and the total score: 0.30+ is good, 0.10–0.29 fair. Below 0.10 is flagged; a negative value usually means a wrong key or a misleading question.',
            })}
          </li>
          <li>
            {t('tests.qaLegendResponses', {
              defaultValue:
                'Responses show how many analysed attempts chose each option; the correct option is marked ✓. A popular wrong option points at a specific misconception.',
            })}
          </li>
        </ul>
      </div>
    </div>
  );
}

function QuestionRow({
  row,
  index,
  flagLabels,
}: {
  row: QuestionAnalysisRow;
  index: number;
  flagLabels: Record<Flag, string>;
}) {
  const { t } = useTranslation();
  const p = row.difficulty_pct / 100;
  const flags = flagsFor(row);

  return (
    <tr className="border-b border-neutral-100 align-top">
      <td className="py-2 pe-2 text-neutral-500">{index + 1}</td>
      <td className="max-w-xs py-2 pe-2">
        <span className="line-clamp-2 text-neutral-800" title={row.stem}>
          {row.stem || '—'}
        </span>
        <span className="mt-0.5 block text-[11px] text-neutral-500">
          {row.question_type}
        </span>
      </td>
      <td className="py-2 pe-2 text-neutral-700">{row.attempts}</td>
      <td className="py-2 pe-2">
        <span className="font-medium text-neutral-800">{p.toFixed(2)}</span>
        <span className="ms-1 text-neutral-500">
          ({row.difficulty_pct.toFixed(1)}% · {row.difficulty})
        </span>
        <div
          aria-hidden="true"
          className="mt-1 h-2 w-full overflow-hidden rounded bg-neutral-100"
        >
          <div
            className={`h-full rounded ${difficultyBarClass(p)}`}
            style={{ width: `${Math.min(100, Math.max(0, row.difficulty_pct))}%` }}
          />
        </div>
      </td>
      <td className="py-2 pe-2">
        <span className={discriminationClass(row)}>
          {row.discrimination === null ? '—' : row.discrimination.toFixed(2)}
        </span>
        <span className="ms-1 text-neutral-500">
          {row.discrimination_label === 'not_enough_data'
            ? t('tests.qaNotEnoughDataShort', {
                defaultValue: 'not enough data',
              })
            : row.discrimination_label}
        </span>
      </td>
      <td className="py-2 pe-2">
        <ResponseDistribution row={row} />
      </td>
      <td className="py-2">
        {flags.length === 0 ? (
          <span className="text-neutral-400">—</span>
        ) : (
          <span className="flex flex-wrap gap-1">
            {flags.map((flag) => (
              <span
                key={flag}
                className={`rounded px-1.5 py-0.5 text-[11px] font-medium ${FLAG_STYLES[flag]}`}
              >
                {flagLabels[flag]}
              </span>
            ))}
          </span>
        )}
      </td>
    </tr>
  );
}

function ResponseDistribution({ row }: { row: QuestionAnalysisRow }) {
  const { t } = useTranslation();

  if (row.response_distribution === null) {
    return (
      <span className="text-neutral-500">
        {t('tests.qaNoDistribution', {
          defaultValue: 'No option breakdown for this type',
        })}
        {row.unanswered > 0 ? (
          <>
            {' · '}
            {t('tests.qaUnanswered', {
              count: row.unanswered,
              defaultValue: '{{count}} unanswered',
            })}
          </>
        ) : null}
      </span>
    );
  }

  return (
    <div className="space-y-1">
      {row.response_distribution.map((option) => (
        <div key={option.option_id} className="flex items-center gap-2">
          <span
            className={`min-w-0 flex-1 truncate ${
              option.is_correct
                ? 'font-medium text-emerald-800'
                : 'text-neutral-700'
            }`}
            title={option.text}
          >
            {option.is_correct ? '✓ ' : ''}
            {option.text || option.option_id}
          </span>
          <span
            aria-hidden="true"
            className="h-2 w-16 shrink-0 overflow-hidden rounded bg-neutral-100"
          >
            <span
              className={`block h-full rounded ${
                option.is_correct ? 'bg-emerald-500' : 'bg-neutral-400'
              }`}
              style={{ width: `${Math.min(100, Math.max(0, option.pct))}%` }}
            />
          </span>
          <span className="w-16 shrink-0 text-end tabular-nums text-neutral-600">
            {option.count} · {option.pct.toFixed(1)}%
          </span>
        </div>
      ))}
      {row.unanswered > 0 ? (
        <p className="text-[11px] italic text-neutral-500">
          {t('tests.qaUnanswered', {
            count: row.unanswered,
            defaultValue: '{{count}} unanswered',
          })}
        </p>
      ) : null}
    </div>
  );
}
