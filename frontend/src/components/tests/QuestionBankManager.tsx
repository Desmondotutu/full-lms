import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';

import { questionCategoriesApi, questionsApi } from '@/api/assessment';
import { totalCount, unpackList } from '@/api/pagination';
import type { PaginatedResponse } from '@/api/pagination';
import { Modal } from '@/components/Modal';
import { AiGenerateDrawer } from '@/components/ai/AiGenerateDrawer';
import { useToast } from '@/hooks/useToast';
import type {
  QuestionCategory,
  QuestionListEntry,
  QuestionType,
} from '@/types/assessment';
import { QUESTION_TYPE_OPTIONS, QuestionEditor } from './QuestionEditor';

/**
 * Question Bank management (P0b gap closure): banks (question categories)
 * on the left, the selected bank's questions on the right — or every
 * question via "All questions". Authoring happens in QuestionEditor;
 * publish / retire / delete act on the list rows directly.
 */

export interface QuestionBankManagerProps {
  /** Shown as a Close button when rendered inside a dialog. */
  onClose?: () => void;
  /**
   * Course offering the AI generator should target. Threaded from the
   * Tests tab / course question-banks dialog; when absent the generate
   * drawer shows an offering picker instead.
   */
  offeringId?: number | null;
}

const PAGE_SIZE = 25;

const STATUSES: Array<{ value: string; defaultLabel: string }> = [
  { value: '', defaultLabel: 'All statuses' },
  { value: 'draft', defaultLabel: 'Draft' },
  { value: 'review', defaultLabel: 'In review' },
  { value: 'published', defaultLabel: 'Published' },
  { value: 'retired', defaultLabel: 'Retired' },
];

function errorDetail(error: unknown, fallback: string): string {
  const data = (error as { response?: { data?: unknown } })?.response?.data;
  if (data && typeof data === 'object') {
    const record = data as Record<string, unknown>;
    const detail = record.detail ?? record.error ?? Object.values(record)[0];
    if (typeof detail === 'string') return detail;
    if (Array.isArray(detail) && detail.length > 0) return String(detail[0]);
    if (detail && typeof detail === 'object') {
      const first = Object.values(detail as Record<string, unknown>)[0];
      if (typeof first === 'string') return first;
      if (Array.isArray(first) && first.length > 0) return String(first[0]);
    }
  }
  return fallback;
}

function slugify(name: string): string {
  return name
    .toLowerCase()
    .normalize('NFD')
    .replace(/[̀-ͯ]/g, '')
    .replace(/[^a-z0-9]+/g, '-')
    .replace(/^-+|-+$/g, '')
    .slice(0, 60);
}

function statusBadgeClass(status: QuestionListEntry['status']): string {
  switch (status) {
    case 'published':
      return 'bg-emerald-100 text-emerald-800';
    case 'review':
      return 'bg-amber-100 text-amber-800';
    case 'retired':
      return 'bg-neutral-200 text-neutral-500 line-through';
    default:
      return 'bg-neutral-200 text-neutral-700';
  }
}

export function QuestionBankManager({ onClose, offeringId }: QuestionBankManagerProps) {
  const { t } = useTranslation();
  const { toast } = useToast();
  const queryClient = useQueryClient();

  const [bankSearch, setBankSearch] = useState('');
  /** null = "All questions". */
  const [selectedBankId, setSelectedBankId] = useState<number | null>(null);
  const [showNewBank, setShowNewBank] = useState(false);
  const [bankName, setBankName] = useState('');
  const [bankCode, setBankCode] = useState('');
  const [codeTouched, setCodeTouched] = useState(false);
  const [bankDescription, setBankDescription] = useState('');

  const [questionSearch, setQuestionSearch] = useState('');
  const [typeFilter, setTypeFilter] = useState<'' | QuestionType>('');
  const [statusFilter, setStatusFilter] = useState('');
  const [page, setPage] = useState(1);

  const [aiGenerateOpen, setAiGenerateOpen] = useState(false);
  const [editorOpen, setEditorOpen] = useState(false);
  const [editingQuestionId, setEditingQuestionId] = useState<number | null>(
    null,
  );
  const [deleting, setDeleting] = useState<QuestionListEntry | null>(null);

  const banksQuery = useQuery({
    queryKey: ['question-banks', bankSearch],
    queryFn: async () => {
      const params: Record<string, string> = {
        ordering: 'name',
        page_size: '100',
      };
      if (bankSearch.trim()) params.search = bankSearch.trim();
      return unpackList(
        (await questionCategoriesApi.list(params)).data,
      ) as QuestionCategory[];
    },
  });
  const banks = banksQuery.data ?? [];
  const selectedBank = banks.find((bank) => bank.id === selectedBankId) ?? null;

  const questionsQuery = useQuery({
    queryKey: [
      'questions',
      selectedBankId,
      questionSearch,
      typeFilter,
      statusFilter,
      page,
    ],
    queryFn: async () => {
      const params: Record<string, string> = {
        page: String(page),
        page_size: String(PAGE_SIZE),
      };
      if (selectedBankId != null) params.category = String(selectedBankId);
      if (questionSearch.trim()) params.search = questionSearch.trim();
      if (typeFilter) params.question_type = typeFilter;
      if (statusFilter) params.status = statusFilter;
      // The list endpoint returns compact QuestionListEntry rows.
      const data = (await questionsApi.list(params)).data as unknown as
        | PaginatedResponse<QuestionListEntry>
        | QuestionListEntry[];
      return {
        rows: unpackList(data),
        count: totalCount(data),
      };
    },
  });
  const questions = questionsQuery.data?.rows ?? [];
  const questionCount = questionsQuery.data?.count ?? 0;
  const pageCount = Math.max(1, Math.ceil(questionCount / PAGE_SIZE));

  const invalidate = () => {
    queryClient.invalidateQueries({ queryKey: ['questions'] });
    queryClient.invalidateQueries({ queryKey: ['question-banks'] });
  };

  const resetPage = () => setPage(1);

  const createBank = useMutation({
    mutationFn: () =>
      questionCategoriesApi.create({
        name: bankName.trim(),
        code: (codeTouched ? bankCode : slugify(bankName)).trim(),
        description: bankDescription.trim(),
      }),
    onSuccess: (response) => {
      invalidate();
      setShowNewBank(false);
      setBankName('');
      setBankCode('');
      setCodeTouched(false);
      setBankDescription('');
      setSelectedBankId(response.data.id);
      resetPage();
      toast(
        t('questionBank.bankCreated', { defaultValue: 'Question bank created.' }),
        'success',
      );
    },
    onError: (error: unknown) =>
      toast(
        errorDetail(
          error,
          t('questionBank.bankCreateFailed', {
            defaultValue: 'Could not create the question bank.',
          }),
        ),
        'error',
      ),
  });

  const publishQuestion = useMutation({
    mutationFn: (id: number) => questionsApi.publish(id),
    onSuccess: () => {
      invalidate();
      toast(
        t('questionBank.questionPublished', {
          defaultValue: 'Question published.',
        }),
        'success',
      );
    },
    onError: (error: unknown) =>
      toast(
        errorDetail(
          error,
          t('questionBank.publishFailed', {
            defaultValue: 'Could not publish the question.',
          }),
        ),
        'error',
      ),
  });

  const retireQuestion = useMutation({
    mutationFn: (id: number) => questionsApi.retire(id),
    onSuccess: () => {
      invalidate();
      toast(
        t('questionBank.questionRetired', { defaultValue: 'Question retired.' }),
        'success',
      );
    },
    onError: (error: unknown) =>
      toast(
        errorDetail(
          error,
          t('questionBank.retireFailed', {
            defaultValue: 'Could not retire the question.',
          }),
        ),
        'error',
      ),
  });

  const deleteQuestion = useMutation({
    mutationFn: (id: number) => questionsApi.delete(id),
    onSuccess: () => {
      invalidate();
      setDeleting(null);
      toast(
        t('questionBank.questionDeleted', { defaultValue: 'Question deleted.' }),
        'success',
      );
    },
    onError: (error: unknown) =>
      toast(
        errorDetail(
          error,
          t('questionBank.deleteFailed', {
            defaultValue: 'Could not delete the question.',
          }),
        ),
        'error',
      ),
  });

  const typeLabel = (type: QuestionType): string => {
    const option = QUESTION_TYPE_OPTIONS.find((o) => o.value === type);
    return option
      ? t(option.labelKey, { defaultValue: option.defaultLabel })
      : type;
  };

  const bankButtonClass = (active: boolean) =>
    `flex w-full items-center justify-between gap-2 rounded px-2 py-1.5 text-left text-sm ${
      active
        ? 'bg-primary-50 font-medium text-primary-800'
        : 'text-neutral-700 hover:bg-neutral-100'
    }`;

  return (
    <section className="space-y-4">
      <header className="flex flex-wrap items-center justify-between gap-3">
        <h2 className="text-sm font-semibold text-neutral-900">
          {t('questionBank.title', { defaultValue: 'Question bank' })}
        </h2>
        {onClose ? (
          <button
            type="button"
            onClick={onClose}
            className="rounded border border-neutral-300 bg-white px-3 py-1.5 text-xs text-neutral-700 hover:bg-neutral-100"
          >
            {t('common.close', { defaultValue: 'Close' })}
          </button>
        ) : null}
      </header>

      <div className="grid grid-cols-1 gap-4 lg:grid-cols-[16rem_minmax(0,1fr)]">
        {/* ── Banks ── */}
        <div className="space-y-2">
          <div className="flex items-center gap-2">
            <input
              value={bankSearch}
              onChange={(e) => setBankSearch(e.target.value)}
              placeholder={t('questionBank.searchBanks', {
                defaultValue: 'Search banks…',
              })}
              className="input min-w-0 flex-1 text-sm"
            />
            <button
              type="button"
              onClick={() => setShowNewBank((open) => !open)}
              className="shrink-0 rounded bg-primary-700 px-2.5 py-1.5 text-xs font-medium text-white hover:bg-primary-800"
            >
              {t('questionBank.newBank', { defaultValue: 'New bank' })}
            </button>
          </div>

          {showNewBank ? (
            <form
              className="space-y-2 rounded border border-neutral-200 bg-neutral-50 p-3"
              onSubmit={(event) => {
                event.preventDefault();
                if (bankName.trim()) createBank.mutate();
              }}
            >
              <label className="block text-xs text-neutral-600">
                {t('questionBank.bankNameLabel', { defaultValue: 'Bank name' })}
                <input
                  value={bankName}
                  onChange={(e) => setBankName(e.target.value)}
                  required
                  maxLength={255}
                  className="input mt-1 w-full text-sm"
                />
              </label>
              <label className="block text-xs text-neutral-600">
                {t('questionBank.bankCodeLabel', { defaultValue: 'Code' })}
                <input
                  value={codeTouched ? bankCode : slugify(bankName)}
                  onChange={(e) => {
                    setCodeTouched(true);
                    setBankCode(e.target.value);
                  }}
                  required
                  maxLength={60}
                  className="input mt-1 w-full text-sm"
                />
              </label>
              <label className="block text-xs text-neutral-600">
                {t('questionBank.bankDescriptionLabel', {
                  defaultValue: 'Description',
                })}
                <textarea
                  value={bankDescription}
                  onChange={(e) => setBankDescription(e.target.value)}
                  rows={2}
                  className="input mt-1 w-full text-sm"
                />
              </label>
              <div className="flex items-center gap-2">
                <button
                  type="submit"
                  disabled={createBank.isPending || !bankName.trim()}
                  className="rounded bg-primary-700 px-3 py-1.5 text-xs font-medium text-white hover:bg-primary-800 disabled:opacity-50"
                >
                  {createBank.isPending
                    ? t('common.saving', { defaultValue: 'Saving…' })
                    : t('questionBank.createBank', {
                        defaultValue: 'Create bank',
                      })}
                </button>
                <button
                  type="button"
                  onClick={() => setShowNewBank(false)}
                  className="rounded border border-neutral-300 bg-white px-3 py-1.5 text-xs text-neutral-700 hover:bg-neutral-100"
                >
                  {t('common.cancel', { defaultValue: 'Cancel' })}
                </button>
              </div>
            </form>
          ) : null}

          <nav
            aria-label={t('questionBank.banksLabel', {
              defaultValue: 'Question banks',
            })}
            className="rounded border border-neutral-200 bg-white p-1"
          >
            <button
              type="button"
              onClick={() => {
                setSelectedBankId(null);
                resetPage();
              }}
              className={bankButtonClass(selectedBankId === null)}
            >
              <span className="min-w-0 truncate">
                {t('questionBank.allQuestions', {
                  defaultValue: 'All questions',
                })}
              </span>
            </button>
            {banksQuery.isLoading ? (
              <p className="px-2 py-1.5 text-xs text-neutral-500">
                {t('questionBank.loadingBanks', {
                  defaultValue: 'Loading banks…',
                })}
              </p>
            ) : banksQuery.isError ? (
              <p className="px-2 py-1.5 text-xs text-danger-700">
                {t('common.error')}
              </p>
            ) : banks.length === 0 ? (
              <p className="px-2 py-1.5 text-xs text-neutral-500">
                {bankSearch.trim()
                  ? t('questionBank.noBanksMatch', {
                      defaultValue: 'No banks match your search.',
                    })
                  : t('questionBank.noBanks', {
                      defaultValue: 'No question banks yet.',
                    })}
              </p>
            ) : (
              banks.map((bank) => (
                <button
                  key={bank.id}
                  type="button"
                  onClick={() => {
                    setSelectedBankId(bank.id);
                    resetPage();
                  }}
                  className={bankButtonClass(selectedBankId === bank.id)}
                >
                  <span className="min-w-0 truncate">{bank.name}</span>
                  <span className="shrink-0 rounded bg-neutral-100 px-1.5 py-0.5 text-[11px] text-neutral-600">
                    {bank.question_count ?? 0}
                  </span>
                </button>
              ))
            )}
          </nav>
          {selectedBank?.description ? (
            <p className="text-xs text-neutral-500">
              {selectedBank.description}
            </p>
          ) : null}
        </div>

        {/* ── Questions ── */}
        <div className="min-w-0 space-y-3">
          <div className="flex flex-wrap items-center gap-2">
            <h3 className="mr-auto min-w-0 truncate text-sm font-medium text-neutral-800">
              {selectedBank
                ? selectedBank.name
                : t('questionBank.allQuestions', {
                    defaultValue: 'All questions',
                  })}
            </h3>
            <button
              type="button"
              onClick={() => setAiGenerateOpen(true)}
              className="rounded border border-indigo-300 px-3 py-1.5 text-xs font-medium text-indigo-700 hover:bg-indigo-50"
            >
              {t('aiGenerate.button')}
            </button>
            <button
              type="button"
              onClick={() => {
                setEditingQuestionId(null);
                setEditorOpen(true);
              }}
              className="rounded bg-primary-700 px-3 py-1.5 text-xs font-medium text-white hover:bg-primary-800"
            >
              {t('questionBank.newQuestion', { defaultValue: 'New question' })}
            </button>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <input
              value={questionSearch}
              onChange={(e) => {
                setQuestionSearch(e.target.value);
                resetPage();
              }}
              placeholder={t('questionBank.searchQuestions', {
                defaultValue: 'Search questions…',
              })}
              className="input min-w-[10rem] flex-1 text-sm"
            />
            <select
              value={typeFilter}
              onChange={(e) => {
                setTypeFilter(e.target.value as '' | QuestionType);
                resetPage();
              }}
              aria-label={t('questionBank.typeFilterLabel', {
                defaultValue: 'Filter by type',
              })}
              className="input text-sm"
            >
              <option value="">
                {t('questionBank.allTypes', { defaultValue: 'All types' })}
              </option>
              {QUESTION_TYPE_OPTIONS.map((option) => (
                <option key={option.value} value={option.value}>
                  {t(option.labelKey, { defaultValue: option.defaultLabel })}
                </option>
              ))}
            </select>
            <select
              value={statusFilter}
              onChange={(e) => {
                setStatusFilter(e.target.value);
                resetPage();
              }}
              aria-label={t('questionBank.statusFilterLabel', {
                defaultValue: 'Filter by status',
              })}
              className="input text-sm"
            >
              {STATUSES.map((status) => (
                <option key={status.value || 'all'} value={status.value}>
                  {t(`questionBank.status.${status.value || 'all'}`, {
                    defaultValue: status.defaultLabel,
                  })}
                </option>
              ))}
            </select>
          </div>

          {questionsQuery.isLoading ? (
            <p className="text-sm text-neutral-500">
              {t('questionBank.loadingQuestions', {
                defaultValue: 'Loading questions…',
              })}
            </p>
          ) : questionsQuery.isError ? (
            <p className="text-sm text-danger-700">{t('common.error')}</p>
          ) : questions.length === 0 ? (
            <div className="rounded-lg border border-neutral-200 bg-white p-10 text-center">
              <h3 className="text-sm font-semibold text-neutral-800">
                {t('questionBank.emptyTitle', {
                  defaultValue: 'No questions here yet',
                })}
              </h3>
              <p className="mx-auto mt-1 max-w-sm text-sm text-neutral-500">
                {t('questionBank.emptyBody', {
                  defaultValue:
                    'Create a question, or adjust the search and filters.',
                })}
              </p>
            </div>
          ) : (
            <div className="overflow-x-auto rounded border border-neutral-200 bg-white">
              <table className="w-full text-left text-sm">
                <thead>
                  <tr className="border-b border-neutral-200 text-[11px] uppercase tracking-wide text-neutral-500">
                    <th className="px-3 py-2 font-medium">
                      {t('questionBank.columnTitle', { defaultValue: 'Title' })}
                    </th>
                    <th className="px-3 py-2 font-medium">
                      {t('questionBank.columnType', { defaultValue: 'Type' })}
                    </th>
                    <th className="px-3 py-2 font-medium">
                      {t('questionBank.columnStatus', {
                        defaultValue: 'Status',
                      })}
                    </th>
                    <th className="px-3 py-2 font-medium">
                      {t('questionBank.columnVersion', {
                        defaultValue: 'Version',
                      })}
                    </th>
                    <th className="px-3 py-2 font-medium">
                      {t('questionBank.columnPoints', {
                        defaultValue: 'Points',
                      })}
                    </th>
                    <th className="px-3 py-2 text-right font-medium">
                      {t('questionBank.columnActions', {
                        defaultValue: 'Actions',
                      })}
                    </th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-neutral-100">
                  {questions.map((question) => (
                    <tr key={question.id} className="align-top">
                      <td className="min-w-0 px-3 py-2">
                        <span className="font-medium text-neutral-900">
                          {question.title}
                        </span>
                        {selectedBankId === null &&
                        question.categories_names.length > 0 ? (
                          <span className="block truncate text-[11px] text-neutral-500">
                            {question.categories_names.join(', ')}
                          </span>
                        ) : null}
                      </td>
                      <td className="whitespace-nowrap px-3 py-2 text-xs text-neutral-600">
                        {typeLabel(question.question_type)}
                      </td>
                      <td className="whitespace-nowrap px-3 py-2">
                        <span
                          className={`rounded px-1.5 py-0.5 text-[11px] font-medium ${statusBadgeClass(question.status)}`}
                        >
                          {t(`questionBank.status.${question.status}`, {
                            defaultValue:
                              question.status === 'review'
                                ? 'In review'
                                : question.status[0].toUpperCase() +
                                  question.status.slice(1),
                          })}
                        </span>
                      </td>
                      <td className="whitespace-nowrap px-3 py-2 text-xs text-neutral-600">
                        v{question.current_version_number}
                      </td>
                      <td className="whitespace-nowrap px-3 py-2 text-xs text-neutral-600">
                        {question.points == null
                          ? '—'
                          : String(Number(question.points) || 0)}
                      </td>
                      <td className="whitespace-nowrap px-3 py-2 text-right">
                        <div className="flex flex-wrap justify-end gap-1.5">
                          <button
                            type="button"
                            onClick={() => {
                              setEditingQuestionId(question.id);
                              setEditorOpen(true);
                            }}
                            className="rounded border border-neutral-300 px-2 py-1 text-xs text-neutral-700 hover:bg-neutral-100"
                          >
                            {t('common.edit', { defaultValue: 'Edit' })}
                          </button>
                          {question.status === 'draft' ? (
                            <button
                              type="button"
                              disabled={publishQuestion.isPending}
                              onClick={() =>
                                publishQuestion.mutate(question.id)
                              }
                              className="rounded border border-neutral-300 px-2 py-1 text-xs text-neutral-700 hover:bg-neutral-100 disabled:opacity-50"
                            >
                              {t('questionBank.publish', {
                                defaultValue: 'Publish',
                              })}
                            </button>
                          ) : null}
                          {question.status === 'published' ? (
                            <button
                              type="button"
                              disabled={retireQuestion.isPending}
                              onClick={() => retireQuestion.mutate(question.id)}
                              className="rounded border border-neutral-300 px-2 py-1 text-xs text-neutral-700 hover:bg-neutral-100 disabled:opacity-50"
                            >
                              {t('questionBank.retire', {
                                defaultValue: 'Retire',
                              })}
                            </button>
                          ) : null}
                          <button
                            type="button"
                            onClick={() => setDeleting(question)}
                            className="rounded border border-neutral-300 px-2 py-1 text-xs text-danger-700 hover:bg-neutral-100"
                          >
                            {t('common.delete', { defaultValue: 'Delete' })}
                          </button>
                        </div>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}

          {questionCount > PAGE_SIZE ? (
            <div className="flex items-center justify-between gap-2 text-xs text-neutral-600">
              <span>
                {t('questionBank.pageOf', {
                  page,
                  pages: pageCount,
                  count: questionCount,
                  defaultValue: 'Page {{page}} of {{pages}} ({{count}} questions)',
                })}
              </span>
              <div className="flex gap-1.5">
                <button
                  type="button"
                  disabled={page <= 1}
                  onClick={() => setPage((p) => Math.max(1, p - 1))}
                  className="rounded border border-neutral-300 bg-white px-2 py-1 text-neutral-700 hover:bg-neutral-100 disabled:opacity-40"
                >
                  {t('common.previous', { defaultValue: 'Previous' })}
                </button>
                <button
                  type="button"
                  disabled={page >= pageCount}
                  onClick={() =>
                    setPage((p) => Math.min(pageCount, p + 1))
                  }
                  className="rounded border border-neutral-300 bg-white px-2 py-1 text-neutral-700 hover:bg-neutral-100 disabled:opacity-40"
                >
                  {t('common.next', { defaultValue: 'Next' })}
                </button>
              </div>
            </div>
          ) : null}
        </div>
      </div>

      {aiGenerateOpen ? (
        <AiGenerateDrawer
          open
          mode="assessment"
          initialOfferingId={offeringId ?? null}
          initialCategoryId={selectedBankId}
          initialCategoryName={selectedBank?.name}
          onClose={() => setAiGenerateOpen(false)}
          onPublished={invalidate}
        />
      ) : null}

      <QuestionEditor
        open={editorOpen}
        onClose={() => setEditorOpen(false)}
        bankId={selectedBankId}
        questionId={editingQuestionId}
        onSaved={invalidate}
      />

      <Modal
        open={deleting !== null}
        onClose={() => setDeleting(null)}
        title={t('questionBank.deleteTitle', {
          defaultValue: 'Delete question?',
        })}
      >
        <p className="text-sm text-neutral-600">
          {t('questionBank.deleteBody', {
            title: deleting?.title ?? '',
            defaultValue:
              '“{{title}}” will be permanently deleted. Questions already used in tests should be retired instead.',
          })}
        </p>
        <div className="mt-4 flex items-center gap-2">
          <button
            type="button"
            disabled={deleteQuestion.isPending || deleting === null}
            onClick={() => {
              if (deleting) deleteQuestion.mutate(deleting.id);
            }}
            className="rounded bg-danger-600 px-3 py-1.5 text-xs font-medium text-white hover:opacity-90 disabled:opacity-50"
          >
            {deleteQuestion.isPending
              ? t('common.saving', { defaultValue: 'Saving…' })
              : t('common.delete', { defaultValue: 'Delete' })}
          </button>
          <button
            type="button"
            onClick={() => setDeleting(null)}
            className="rounded border border-neutral-300 bg-white px-3 py-1.5 text-xs text-neutral-700 hover:bg-neutral-100"
          >
            {t('common.cancel', { defaultValue: 'Cancel' })}
          </button>
        </div>
      </Modal>
    </section>
  );
}

export default QuestionBankManager;
